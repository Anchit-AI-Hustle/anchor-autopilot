"""End-to-end stages used by the CLI and the GitHub Actions workflow."""
from __future__ import annotations

import re
import shutil
import time
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path

from . import catalog, cloud_gpu, craft, gapfill, ledger, lyric_dupes, lyriccheck, lyrics, originality, quota, songgate
from .art import make_cover, og_card
from .audio import (same_octave, analyze, arc, beat_phase, best_window, cut, decode, encode_flac, encode_mp3,
                    estimate_key, master, quality_gate)
from .brief import describe, make_brief, post_time
from .copy import write as write_copy
from .config import CATALOG_PATH, SITE, STATUS_PATH, Profile, env
from .music import get_engine
from .queue import QUEUE, _title_from, mark_done, next_track
from .publish import Buffer, BufferError, build_post_input, build_reel_input, schedule_for, verify_media_url
from .seo import description as seo_description, genre_phrase, hook_title, genre_free_title
from .youtube import YouTube, YouTubeError, configured as youtube_configured, playlist_id
from .unique import COVER_MIN_DISTANCE, check_audio, is_same_record, nearest_cover, sounds_alike
from .util import iso, log, read_json, seed_from, split_drop_id, utcnow, write_json
from .video import poster_frame, render_full, render_short


class QualityError(RuntimeError):
    pass


class SongGateHeld(QualityError):
    """No take passed QC and the song gate, so this slot posts nothing (Anchit, 2026-10-24 and
    2026-10-29: a hard gate; only songs that pass go out). ``attempts`` is the attempts log,
    each take with its gate measures and reasons."""

    def __init__(self, message: str, attempts: list | None = None):
        super().__init__(message)
        self.attempts = attempts or []


def keep_takes(out_dir: Path, takes: list[dict]) -> None:
    """The sung takes of a song that is held, as MP3s beside held.json, so they can be heard."""
    for t in takes:
        (out_dir / "held-takes").mkdir(parents=True, exist_ok=True)
        heard = t["mastered"]["master_wav"] if t["mastered"] else t["raw"]
        try:
            encode_mp3(heard, out_dir / "held-takes" / f"take-{t['attempt'] + 1}.mp3", 192)
        except RuntimeError as exc:                  # a copy to listen to must not hide why the song is held
            log(f"make: take {t['attempt'] + 1} was not kept: {exc}")


# a take is never published if it is broken, not original, or sings words it must not, even when
# every take was held (a production note sung, 2026-10-26; a title sung wrong, 2026-10-30)
NEVER_SHIP = ("audio contains NaN", "too quiet / near silent", "sounds like released drop",
              "sings its production notes", "title sung wrong",
              # Lyric recognition failures are never near misses, even with best-held opt-in.
              "the words cannot be made out", "lyric recogniser", "lyric recognition",
              # broken audio is never a "near miss" (2026-11-28 audit: three hard tech songs went
              # out with a kick/bass share of 0.001 to 0.035, i.e. no kick and no bass at all, and
              # one with a 2.5 s hole in the middle, because only the gate's structure was weighed)
              "no low end", "dropout of", "too many dropouts mended",
              "song gate: the music cuts to silence",
              "song gate: no part sounds different from the rest",
              "song gate: the music keeps breaking off")

# More than two cloned-bar gap repairs leaves audible stutter/repetition glitches in the track.
MAX_MENDED_GAPS = 2

# How far past a song-gate limit a held take may sit and still go out when ANCHOR_SHIP_BEST_HELD=1, in
# units of the spread of Anchit's own songs on that measure (songgate.REFERENCE). 2026-11-28
# audit: 23 of the takes published as "best held" in Nov 2026 missed by up to 0.7 of that spread
# (noise_score 0.066 against a limit of 0.046 and his songs' 0.016 to 0.043: mostly noise, not
# notes). A near miss (section_changes 7 against 7.1) can still ship when explicitly opted in.
NEAR_MISS = 0.25


def ship_best_held() -> bool:
    """Off by default (2026-12-01: never auto-publish a take that failed the Song Gate).
    Set ANCHOR_SHIP_BEST_HELD=1 to opt in to publishing a near-miss held take."""
    return env("ANCHOR_SHIP_BEST_HELD", "0") == "1"


def miss_by(fail: dict) -> float:
    """How far one song-gate fail sits past its limit, in spreads of Anchit's songs (0 at the limit)."""
    lo, hi = songgate.REFERENCE.get(fail.get("check"), (0.0, 1.0))
    spread = max(abs(hi - lo), 1e-9)
    try:
        return abs(float(fail["value"]) - float(fail["limit"])) / spread
    except (KeyError, TypeError, ValueError):
        return float("inf")


def near_miss(held: dict) -> bool:
    """A held take that is close enough to Anchit's songs to go out when nothing passed: measured by
    the song gate (when the gate is on), and every gate fail within NEAR_MISS of its limit."""
    gate_fails = held.get("gate_fails")
    if gate_fails is None:
        # never measured: with the gate on, an unmeasured take is not published as "close enough"
        return held.get("mastered") is not None or not songgate.enabled()
    return all(miss_by(f) <= NEAR_MISS for f in gate_fails)


def pick_best_held(held: list[dict]) -> dict | None:
    """The best of the held takes, or None when every one is broken, a copy (NEVER_SHIP) or clearly
    off Anchit's sound (more than NEAR_MISS past a gate limit). A take that passed QC and was held
    only by the song gate comes first (highest gate score), then the take with the fewest fails,
    then the earliest."""
    ok = [h for h in held if not any(f.startswith(NEVER_SHIP) for f in h["fails"]) and near_miss(h)]
    if not ok:
        return None
    return min(ok, key=lambda h: (h["mastered"] is None, -(h["score"] or 0.0), len(h["fails"]), h["attempt"]))


REDO_PATH = Path(__file__).resolve().parent.parent / "artist" / "redo.json"


def redo_for(profile: Profile, day: str, hist: list, path: Path = REDO_PATH) -> dict | None:
    """The held song this slot makes again first, from artist/redo.json ({drop id: {song, lane}}),
    or None. A song already released, or a song or lane that no longer exists, is skipped."""
    from . import songbook
    entry = (read_json(path, {}) or {}).get(day)
    if not entry:
        return None
    song = songbook.find(entry.get("song"))
    lane = next((l for l in profile.active_lanes if l.id == entry.get("lane")), None)
    if song is None or lane is None:
        log(f"redo: {day}: song {entry.get('song')!r} or lane {entry.get('lane')!r} not found; skipped")
        return None
    if any((d.get("title") or "").lower() == song.title.lower() for d in hist):
        log(f"redo: {day}: {song.title!r} is already out; skipped")
        return None
    log(f"redo: {day} makes {song.title!r} ({lane.name}) again first")
    return {"song": song, "lane": lane.id}


ART_TRIES = 24
THUMB_MIN_DISTANCE = 50      # of 256: under this two thumbnails look alike at a glance
# where the covers and thumbnails already out are kept (tests point this at an empty folder)
ART_SITE = SITE


def song_picture(profile: Profile, brief: dict, master_audio):
    """A function variant -> the picture drawn from this song (anchor/soundart.py), or None when
    the audio tools are missing (the fixed motifs of art.procedural then)."""
    try:
        from . import genres as genremod, soundart
        from .audio import SR as AUDIO_SR
        feat = soundart.features(master_audio, AUDIO_SR, float(brief["bpm"]))
    except Exception as exc:  # noqa: BLE001 - art never stops a song
        log(f"art: song picture unavailable ({type(exc).__name__}: {exc}); procedural art")
        return None
    gs = tuple(genremod.for_lane(profile, brief["lane"]))
    minor = "minor" in str(brief.get("key", "")).lower()
    return lambda variant: soundart.render(feat, gs, minor, variant=variant)


def thumb_distance(out_dir: Path, brief: dict, profile: Profile, thumbs_dir: Path) -> tuple[float, str | None]:
    """The thumbnail this cover makes (the 16:9 frame), against every thumbnail already out."""
    from PIL import Image
    from .video import frame_169
    # measured exactly as it will be kept: the family's accent (as make_videos draws it), then
    # the 480 px copy keep_thumb stores. A full-size probe in the default accent let 2026-11-22
    # through at 80 against 2026-10-28-2 once it was stored.
    probe = out_dir / "thumb-probe-full.jpg"
    frame_169(out_dir / "cover_art_raw.jpg", brief, genre_phrase(profile.lane(brief["lane"])),
              profile.artist["name"], probe, profile.family(brief["family"]).accent or "#ff3bd4")
    kept = out_dir / "thumb-probe.jpg"
    Image.open(probe).convert("RGB").resize((480, 270), Image.LANCZOS).save(kept, quality=85)
    return nearest_cover(kept, thumbs_dir) if thumbs_dir.exists() else (999.0, None)


def master_take(profile: Profile, raw: Path, work: Path) -> dict:
    """The finishing pass and the master of one take: what the song gate hears is what ships."""
    work.mkdir(parents=True, exist_ok=True)
    # the finishing pass: audible on a phone, wide above the bass, mono below it; a record
    # already in the channel's range passes through untouched
    enhanced = work / "enhanced.wav"
    finish_info = craft.enhance_file(raw, enhanced)
    log(f"craft: finishing pass tone {finish_info.get('tone', 0)} width {finish_info.get('spread', 0)}; phone share "
        f"{finish_info['before']['phone_share']} -> {finish_info['after']['phone_share']}, width "
        f"{finish_info['before']['width']} -> {finish_info['after']['width']}")
    low = finish_info.get("low") or {}
    if low.get("cut_db"):
        log(f"craft: low end {low['low_share']} of the energy under 150 Hz, turned down {low['cut_db']} dB -> {low.get('after')} "
            f"(the references sit near {craft.LOW_TARGET})")
    mix_info = None
    target = profile.music.get("melody_target")
    if target and songgate.enabled():
        # drums under the lead and chords after the finishing pass, which on run 41183306407
        # took a balanced take from 0.837 back to 0.716 (anchor.mixbalance)
        from . import mixbalance
        balanced = work / "balanced.wav"
        try:
            mix_info = mixbalance.balance(enhanced, balanced, float(target),
                                          float(profile.music.get("max_drum_cut_db", 2.5)))
            enhanced = balanced
        except Exception as exc:      # noqa: BLE001  a take is never lost to the mix step
            log(f"mix: left as finished ({exc})")
    # the low end is balanced again on the mixed take: with the drums down the bass is a bigger share
    # of what is left (0.756 -> 0.823 on 2026-11-27). Only nudge the drums again if trimming the lows
    # actually dropped melody_share below target, avoiding an unnecessary extra HPSS pass.
    try:
        relow = craft.balance_low_file(enhanced, work / "low.wav")
        if relow["cut_db"]:
            log(f"craft: low end after the mix {relow['low_share']}, turned down {relow['cut_db']} dB -> {relow.get('after')}")
            before_low = enhanced
            enhanced = work / "low.wav"
            if mix_info is not None:
                from . import mixbalance
                again = mixbalance.balance(enhanced, work / "balanced-low.wav", float(target),
                                           float(profile.music.get("low_fix_drum_cut_db", 1.0)))
                if again["drum_cut_db"] > 0:
                    enhanced = work / "balanced-low.wav"
                # less low end is a flatter spectrum, which the gate reads as noise: on Talk Is Smoke
                # (2026-11-30 test) the take went out at noise_score 0.0483 against 0.0462. A take the
                # low-end balance would push over that line keeps its mix as it was
                limit = songgate.CHECKS["noise_score"][1]
                was = songgate.measure(str(before_low)).get("noise_score", 0.0)
                now = songgate.measure(str(enhanced)).get("noise_score", 0.0)
                if now > limit >= was:
                    log(f"craft: low end left as mixed (noise score {was} -> {now}, limit {limit})")
                    enhanced = before_low
                else:
                    mix_info = {**mix_info, "after": again["after"], "low": relow,
                                "drum_cut_db": round(mix_info["drum_cut_db"] + again["drum_cut_db"], 2)}
    except Exception as exc:          # noqa: BLE001  a take is never lost to the low-end step
        log(f"craft: low end left as mixed ({exc})")
    master_wav = work / "master.wav"
    loud = master(enhanced, master_wav, float(profile.music["loudness_lufs"]),
                  float(profile.music["true_peak_db"]),
                  outro_fade_s=float(profile.music.get("outro_fade_s", 0.0)))
    return {"master_wav": master_wav, "loud": loud, "finish_info": finish_info, "mix_info": mix_info}


def gate_take(mastered: dict, engine: str | None = None, hard: bool = True) -> dict | None:
    """The song gate's verdict on a mastered take, or None when the gate is off (the tests) or
    the engine is the test-tone fixture. A take the gate cannot read is a fail, never a pass."""
    if not songgate.enabled() or engine == "fixture":
        return None
    try:
        result = songgate.check(mastered["master_wav"], hard=hard)
    except Exception as exc:          # noqa: BLE001
        result = {"verdict": "FAIL", "measures": {},
                  "fails": [{"check": "read", "value": None, "limit": None, "unit": "",
                             "why": f"the gate could not measure it: {str(exc)[:160]}", "songs_range": [None, None]}]}
    log(f"song gate: {result['verdict']} {songgate.reasons(result) or ''}")
    return result


def gate_note(result: dict, hard: bool = True) -> dict:
    return {"verdict": result["verdict"], "measures": result.get("measures"), "fails": songgate.reasons(result),
            "score": songgate.score(result.get("measures") or {}, hard=hard)}


def time_for_another_take(deadline: float | None, take_s: list[float], margin_s: float = 1500.0) -> bool:
    """Is there time for one more take before the job's limit? The slowest take so far, plus a
    tenth, plus ``margin_s`` for the cover, the videos and the upload of the files."""
    if not deadline or not take_s:
        return True
    return time.time() + max(take_s) * 1.1 + margin_s < deadline


def to_tempo(raw: Path, stats_audio: dict, brief: dict, engine: str | None) -> tuple[Path, dict]:
    """A take that landed up to a quarter slower than asked is sped up to the asked tempo, pitch
    kept (ffmpeg atempo), instead of being made again (2026-11-12: 7 of 29 AI takes landed near
    150 BPM when 165 to 175 was asked). The song gets shorter by the same factor, so its target
    length follows. The fixture tone loop is left alone."""
    est, target = stats_audio.get("bpm_est"), float(brief["bpm"])
    if not est or engine == "fixture":
        return raw, stats_audio
    near = min((est, est * 2, est / 2), key=lambda e: abs(e - target))
    ratio = target / near
    # up to a quarter (2026-11-14: six takes of one song all landed at 140 for 170, x1.214)
    if not (1.0 / 0.94 <= ratio <= 1.25):
        return raw, stats_audio
    import subprocess
    out = Path(raw).with_name(Path(raw).stem + "-tempo.wav")
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-v", "error", "-i", str(raw), "-filter:a", f"atempo={ratio:.5f}",
                    "-ar", "48000", str(out)], check=True, timeout=600)
    fixed = analyze(decode(out))
    log(f"make: take landed at {est} BPM, asked {target:g}: sped up x{ratio:.3f} -> {fixed.get('bpm_est')} BPM, "
        f"{fixed['duration_s']}s")
    brief["duration_s"] = fixed["duration_s"]
    return out, fixed


def take_plan(profile: Profile, retries: int) -> tuple[int, int]:
    """(takes, best_of): how many takes a slot may render, and after how many passing takes it
    stops and keeps the best. The renderer the run picked sets them ([music.renderers]: the
    Mac GPU renders up to six and keeps the best of three; the cloud GPU and the CPU stop at the
    first pass); ANCHOR_TAKES / ANCHOR_BEST_OF win over that, and ``retries`` is the default."""
    from .music import renderer_settings
    music = renderer_settings(profile.music)
    takes = int(env("ANCHOR_TAKES", "") or music.get("takes") or retries + 1)
    best_of = int(env("ANCHOR_BEST_OF", "") or music.get("best_of") or 1)
    return max(1, takes), max(1, best_of)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def asset_base(profile: Profile, brief: dict) -> str:
    return f"{profile.artist['name']}-{brief['date']}-{slug(brief['title'])}"


def autofill(profile: Profile, queue_dir: Path, catalog_path: Path) -> None:
    """Your newest eligible Suno song into the queue, from the live profile when it answers,
    from the last synced catalogue otherwise. Never a reason for a failed run."""
    from . import autoqueue, suno
    if not autoqueue.settings(profile)["auto"]:
        return
    try:
        songs = suno.catalogue(profile.artist.get("suno_handle", "anchor_at"))["songs"]
    except Exception as exc:      # noqa: BLE001 - offline: use what the site last saw
        log(f"autoqueue: live Suno read failed ({exc}); using the synced catalogue")
        songs = ((catalog.load(catalog_path).get("catalogue") or {}).get("songs")) or []
    try:
        autoqueue.fill(profile, songs, queue_dir, catalog_path)
    except Exception as exc:      # noqa: BLE001
        log(f"autoqueue: skipped: {exc}")


def can_make(profile: Profile, queue_dir: Path | None = None, catalog_path: Path = CATALOG_PATH) -> tuple[bool, str]:
    """Whether today has a song from an allowed source: a new Suno song in the queue, or a
    free engine of the chain (ACE-Step, built later in the same run). Nothing else ever
    makes a drop, and no paid engine is ever in the chain."""
    queue_dir = queue_dir or QUEUE
    if Path(catalog_path) == CATALOG_PATH:
        autofill(profile, queue_dir, catalog_path)
    if next_track(queue_dir):
        return True, "a new Suno song is queued"
    from .music import engine_chain, one_engine
    for name in engine_chain(profile.music):
        try:
            eng = one_engine(profile.music, name)
            if getattr(eng, "built_in_run", False):
                return True, f"{name} is ready (free, open source; built in this run)"
            eng.check()
            return True, f"{name} is ready"
        except Exception as exc:          # noqa: BLE001 - a missing key is the answer, not an error
            reason = str(exc)[:160]
    return False, f"no new Suno song and {reason}"


# ------------------------------------------------------------------------- make
def preflight(profile: Profile, brief: dict) -> list[str]:
    """What is wrong with a brief before a second of audio is rendered ([] = render it): the prompt
    inside its budget, the tempo inside the lane's own range, the words in the shape the lane sings
    (chants for techno, short bars for rap, the title in them for the lyric check), and the tools
    the steps after the render need (ffmpeg, the title font, the art drawn from the audio)."""
    import shutil as _sh
    from . import songbook, songbook_club
    from .brief import CAPTION_BUDGET
    out = []
    lane = profile.lane(brief["lane"])
    cap = brief.get("caption") or ""
    if not cap or len(cap) >= CAPTION_BUDGET:
        out.append(f"prompt {len(cap)} characters (budget {CAPTION_BUDGET})")
    from .brief import ENGINE_CAPTION_MAX
    eng = brief.get("engine_caption")
    if eng is not None and not 0 < len(eng) <= ENGINE_CAPTION_MAX:
        out.append(f"engine prompt {len(eng)} characters (the model reads at most {ENGINE_CAPTION_MAX})")
    # Music Studio requests allow +/-10 BPM around the lane range (matching brief.make_brief)
    pad = 10 if brief.get("studio_id") else 0
    if not (lane.bpm[0] - pad) <= int(brief["bpm"]) <= (lane.bpm[1] + pad):
        out.append(f"{brief['bpm']} BPM outside {lane.name}'s {lane.bpm[0]} to {lane.bpm[1]}")
    if not str(brief.get("title") or "").strip():
        out.append("no title")
    # every song is about something (Anchit, 2026-11-29: "ensure each song has a proper theme")
    if "theme" in brief and not (str(brief.get("theme") or "").strip() and str(brief.get("theme_line") or "").strip()):
        out.append("no theme")
    sheet = brief.get("lyrics") or ""
    bars = [x for x in sheet.splitlines() if x.strip() and not x.strip().startswith("[")]
    if brief.get("arrangement") == "club":
        # A club vocal is concise, but it still needs a real scene and a hook (not a title chant alone).
        club_words = songbook_club.sung_words(sheet)
        if club_words < 18:
            out.append(f"a club lyric has only {club_words} sung words (at least 18)")
        told = songbook.find(str(brief.get("theme") or ""))
        most = songbook_club.WHOLE_MAX_WORDS if told and told.whole else songbook_club.CLUB_MAX_WORDS
        if club_words > most:
            out.append(f"a techno song is a few lines and a hook ({club_words} sung words, at most {most})")
    elif brief.get("arrangement") == "song" and songbook_club.sung_words(sheet) < 80:
        out.append(f"a full song has only {songbook_club.sung_words(sheet)} sung words (at least 80)")
    elif brief.get("arrangement") == "song" and lane.voice == "rap" and bars:
        longest = max(songbook.syllables(x) for x in bars)
        if longest > 10:
            out.append(f"a rap bar of {longest} syllables (at most 10)")
    if bars and brief.get("arrangement") in ("club", "song"):
        said = set(re.findall(r"[a-z']+", sheet.lower()))
        name = [w for w in re.findall(r"[a-z']+", str(brief["title"]).lower()) if len(w) > 2]
        if name and not set(name) <= said:
            out.append("the title is not in the words (the lyric check listens for it)")
    if not _sh.which("ffmpeg"):
        out.append("ffmpeg is missing")
    try:
        from .config import FONTS
        if not (FONTS / "Anton.ttf").exists():
            out.append("the title font is missing")
        from . import soundart  # noqa: F401 - the art is drawn from the audio
    except Exception as exc:  # noqa: BLE001
        out.append(f"art tools: {type(exc).__name__}: {exc}")
    return out


def make(profile: Profile, day: str, out_dir: Path, *, engine_name: str | None = None,
         art_mode: str | None = None, retries: int = 1, catalog_path: Path = CATALOG_PATH,
         queue_dir: Path | None = None, use_queue: bool = True, queue_only: bool = False,
         deadline: float | None = None, brief_fn=None, audio_only: bool = False) -> dict:
    """One drop: your next queued Suno song, or the best take the engine makes.

    Every take goes through QC, the lyric check and then the song gate (Anchit: a hard gate,
    2026-10-24, confirmed 2026-10-29). Takes are rendered until ``best_of`` of them pass or the
    takes or the time (``deadline``, epoch seconds) run out, and the passing take with the
    best gate score ships. When none passes, SongGateHeld says why and nothing ships."""
    # resolved here, not in the signature, so tests can point the queue somewhere empty
    queue_dir = queue_dir or QUEUE
    out_dir.mkdir(parents=True, exist_ok=True)
    hist = catalog.history(catalog.load(catalog_path))
    # use_queue=False exercises the generator even when tracks are waiting - the only way
    # to hear what the model does without spending a queued release to find out
    # only a real run reads Suno; a test with its own catalog never touches the network or the repo's queue
    if use_queue and engine_name not in ("fixture",) and Path(catalog_path) == CATALOG_PATH:
        autofill(profile, queue_dir, catalog_path)
    # the Music Studio (anchor/studio.py) brings its own brief and never takes a queued song
    use_queue = use_queue and brief_fn is None
    queued = next_track(queue_dir) if use_queue and engine_name not in ("fixture",) else None
    while queued:
        try:
            return make_from_queue(profile, day, out_dir, queued, art_mode=art_mode, hist=hist,
                                   catalog_path=catalog_path)
        except SongGateHeld as exc:
            from . import queue as queue_mod
            queue_mod.mark_held(queued["file"], str(exc))
            log(f"queue: rejected {queued.get('title')!r}; continuing with the next queued track or a fresh generation")
            queued = next_track(queue_dir)
    if queue_only:
        raise SongGateHeld("queue-only run found no queued track that passed release QC; no replacement will be generated", [])
    from .producer import room
    # our own room writes and plays the song and the engine only sings over it (anchor/producer)
    engine = room.seat(get_engine(profile.music, engine_name), profile.music, hist)
    out_of_gpus = getattr(cloud_gpu, "NoGpuLeft", ())
    takes, best_of = take_plan(profile, retries)
    # a slot held by an earlier run gets new seeds in the next one, never the same takes again
    salt = env("ANCHOR_SEED_SALT", "")
    gate_on = songgate.enabled()
    attempts_log, take_s, passing, misheard_titles, held_takes = [], [], [], [], []
    redo = redo_for(profile, day, hist) if brief_fn is None else None
    for attempt in range(takes):
        if attempt and not time_for_another_take(deadline, take_s):
            log(f"make: no time for take {attempt + 1} before the job's limit (slowest take "
                f"{max(take_s) / 60:.0f} min); stopping")
            break
        started = time.monotonic()
        # with a run salt, every three takes try a different lane and song: six takes of one
        # song that keeps breaking off post nothing, a second song often passes
        variant = f"{salt}:{attempt // 3}" if salt else ""
        if brief_fn:
            brief = brief_fn(attempt, tuple(misheard_titles), variant)
        elif redo and attempt // 3 == 0:
            # a song held before is made again in its own slot first (artist/redo.json)
            brief = make_brief(profile, day, hist, attempt, avoid_titles=tuple(misheard_titles),
                               lane_id=redo["lane"], song=redo["song"])
        else:
            brief = make_brief(profile, day, hist, attempt, avoid_titles=tuple(misheard_titles), variant=variant)
        if salt:
            brief["seed"] = seed_from("anchor-audio", day, attempt, salt) % 2_000_000_000
        log(f"brief: {brief['title']!r} | {brief['lane_name']} | {brief['bpm']} BPM | {brief['key']} | "
            f"{brief['family_name']} | seed {brief['seed']} | take {attempt + 1} of {takes}")
        # everything that can be known before the render is checked before it (Anchit, 2026-11-29:
        # "ensure first song creation follows all checks before rendering itself"): a brief that
        # would fail later costs seconds here, not a 40 minute render
        wrong = preflight(profile, brief)
        match = lyric_dupes.matching_lyrics(brief.get("lyrics"), hist, exclude_id=day)
        if match:
            wrong.append(f"lyrics match {match.get('title') or match.get('id')}")
            misheard_titles.append(brief["title"])
        if wrong:
            log(f"preflight: take {attempt + 1} not rendered: {'; '.join(wrong)}")
            attempts_log.append({"attempt": attempt, "title": brief["title"], "preflight": wrong})
            continue
        try:
            raw, stats = engine.generate(brief, out_dir / f"gen-{attempt}")
        except room.NotGoodEnough as exc:
            log(f"make: take {attempt + 1} not sung: {exc}")
            attempts_log.append({"attempt": attempt, "title": brief["title"], "ok": False, "fail": [str(exc)]})
            take_s.append(time.monotonic() - started)
            continue
        except out_of_gpus:
            if not passing:
                keep_takes(out_dir, held_takes)
                raise
            # takes that passed every check are not thrown away because the free minutes ran out
            log(f"make: no GPU left; choosing from the {len(passing)} take(s) that passed")
            best_of = len(passing)
            break
        stats_audio = analyze(decode(raw))
        if not stats.get("room"):                    # our own room plays the asked tempo exactly
            raw, stats_audio = to_tempo(raw, stats_audio, brief, stats.get("engine"))
        # a dropout no longer than a bar is mended with the bar before it (anchor/gapfill.py):
        # 2026-11-21, every take of a rap song held for 0.3 to 0.8 s holes, nothing posted
        mended = []
        # (a song from our own room has only the silences it was written with)
        if stats.get("engine") != "fixture" and not stats.get("room"):
            raw, mended = gapfill.mend_file(Path(raw), float(brief["bpm"]))
            if mended:
                stats_audio = analyze(decode(raw))
        ok, fails, warns = quality_gate(stats_audio, brief)
        if mended:
            warns = [*warns, f"mended {len(mended)} short gap(s) with the bar before"]
            if len(mended) > MAX_MENDED_GAPS:
                ok = False
                fails = [*fails, f"too many dropouts mended ({len(mended)}, max {MAX_MENDED_GAPS})"]
        if stats.get("engine") == "fixture":
            # the test engine is a fixed tone loop: its tempo is not a take to make again
            fails = [f for f in fails if not f.startswith("too slow:")]
            ok = not fails
        if stats.get("critic"):
            ok, fails = False, [*fails, *(f"critic: {n}" for n in stats["critic"])]
        # a record that resembles one already out is a failed attempt, same as bad audio
        sim, twin, score = check_audio(raw, catalog_path, out_dir / "unique-audio")
        if twin and (is_same_record(score) or sounds_alike(score)):
            ok = False
            fails = [*fails, f"sounds like released drop {twin} (envelope {score['envelope']:.2f}, "
                             f"spectral sequence {score['sequence']:.2f})"]
        # the craft the channel's best records share: a real breakdown, and a sound that moves.
        # With the song gate on, the gate is the judge (it measures drops, movement and sections
        # against Anchit's own songs) and these are notes; without it a take is sent back while
        # takes remain and the last one ships with a warning
        shape = craft.measure(decode(raw))
        # the fixture engine is a test tone loop with no arrangement to judge
        shape_fails = [] if stats.get("engine") == "fixture" else craft.gate(shape)
        if gate_on and shape_fails:
            warns = [*warns, *(f"craft: {f}" for f in shape_fails)]
        elif shape_fails and attempt < takes - 1:
            ok, fails = False, [*fails, *shape_fails]
        elif shape_fails:
            warns = [*warns, *(f"shipped anyway on the last take: {f}" for f in shape_fails)]
        # the song may sing only its written words, never its production notes (Anchit, 2026-10-26):
        # every take is listened to, and one that sings a direction is made again, never shipped
        heard = {"checked": False, "notes": [], "misheard": [], "variant": [], "coverage": None, "heard": None}
        if stats.get("engine") != "fixture" and brief.get("arrangement") != "instrumental":
            if not lyriccheck.enabled():
                ok = False
                fails = [*fails, "lyric recogniser disabled; vocal take cannot be verified"]
            else:
                heard = lyriccheck.check(raw, brief.get("lyrics"), brief.get("title"))
                if not heard.get("checked"):
                    ok = False
                    fails = [*fails, "lyric recogniser unavailable; vocal take cannot be verified"]
                if heard.get("notes"):
                    ok = False
                    fails = [*fails, f"sings production notes: {'; '.join(heard['notes'][:4])}"]
                misheard = heard.get("misheard") or []
                if misheard:
                    ok = False
                    misheard_titles.append(brief["title"])
                cover = heard.get("coverage")
                if cover is None or cover < lyriccheck.COVERAGE_MIN:
                    ok = False
                    fails = [*fails, f"the words cannot be made out: {round((cover or 0) * 100)} percent "
                                     f"of the written words are heard; {round(lyriccheck.COVERAGE_MIN * 100)} percent required"]
                if misheard:
                    fails = [*fails, f"title sung wrong, not standard English: {', '.join(misheard)}"]
                if heard.get("variant"):
                    warns = [*warns, f"title word also heard as a variant: {', '.join(heard['variant'])}"]
        entry = {"attempt": attempt, "seed": brief["seed"], "ok": ok, "fail": fails, "warn": warns,
                 "heard": (heard.get("heard") or "")[:600] or None, "words_heard": heard.get("coverage"),
                 "lyric_check": {"checked": bool(heard.get("checked")), "coverage": heard.get("coverage"),
                                 "notes": heard.get("notes") or [], "misheard": heard.get("misheard") or []},
                 "craft": {k: v for k, v in shape.items() if k != "breakdowns"} | {"breakdowns": len(shape["breakdowns"])},
                 "nearest_audio": {"id": twin, "similarity": round(sim, 3),
                                   "envelope": round(score["envelope"], 3), "sequence": round(score["sequence"], 3)},
                 "mended_spans": [(float(a), float(d)) for a, d in mended]}
        attempts_log.append(entry)
        mastered, gate_score, gate_fails = None, 0.0, None
        if ok:
            mastered = master_take(profile, raw, out_dir / f"take-{attempt}")
            hard = brief.get("genre_group") == "hardtech"
            gate = gate_take(mastered, stats.get("engine"), hard=hard)
            if gate is not None:
                entry["song_gate"] = gate_note(gate, hard=hard)
                gate_score = entry["song_gate"]["score"]
                gate_fails = gate.get("fails") or []
                if gate["verdict"] != "PASS":
                    ok = entry["ok"] = False
                    fails = entry["fail"] = [*fails, *(f"song gate: {r}" for r in songgate.reasons(gate))]
            if ok and stats.get("engine") != "fixture":
                try:
                    from .producer import critic
                    cm = critic.listen(audio.decode(mastered), float(brief.get("bpm") or 140))
                    cnotes = critic.judge(cm)
                    entry["critic"] = {
                        "pulse_db": cm.get("pulse_db"),
                        "drops": cm.get("drops"),
                        "drop_jump_db": cm.get("drop_jump_db"),
                        "repeat": cm.get("repeat"),
                        "quiet_share": cm.get("quiet_share"),
                        "notes": [n["why"] for n in cnotes],
                    }
                    # Hard musicality gate: reject flat, robotic, zero-drop, or 8-bar-loop takes
                    hard_critic = []
                    if (cm.get("drops") or 0) < 1:
                        hard_critic.append("critic: no drop — nothing arrives")
                    elif (cm.get("drop_jump_db") or 0) < 3.0:
                        hard_critic.append(f"critic: weak drop impact ({cm.get('drop_jump_db')} dB, min 3.0 dB)")
                    if (cm.get("repeat") or 0) > 0.95:
                        hard_critic.append(f"critic: repetitive loop ({cm.get('repeat')}, max 0.95)")
                    if (cm.get("pulse_db") or 0) < 1.0:
                        hard_critic.append(f"critic: stiff groove with no bounce ({cm.get('pulse_db')} dB, min 1.0 dB)")
                    if hard_critic:
                        ok = entry["ok"] = False
                        fails = entry["fail"] = [*fails, *hard_critic]
                    else:
                        # Reward takes with strong bounce, clear drops, and evolving sections
                        bonus = 0.0
                        if cm.get("drops", 0) >= 1 and (cm.get("drop_jump_db") or 0) >= 3.5:
                            bonus += 2.0
                        if 1.0 <= (cm.get("pulse_db") or 0) <= 21.0:
                            bonus += 1.5
                        if (cm.get("repeat") or 1.0) < 0.90:
                            bonus += 1.5
                        bonus -= 1.0 * len(cnotes)
                        gate_score = round(gate_score + bonus, 2)
                except Exception as exc:  # noqa: BLE001 - optional critic scoring never blocks a good take
                    log(f"critic score skipped: {exc}")
        take_s.append(time.monotonic() - started)
        log(f"QC take {attempt + 1}: {'PASS' if ok else 'FAIL'} {fails or ''} {warns or ''}")
        if not ok:
            held_takes.append({"score": gate_score, "attempt": attempt, "brief": brief, "raw": raw, "stats": stats,
                               "stats_audio": stats_audio, "mastered": mastered, "fails": list(fails),
                               "gate_fails": gate_fails})
        if ok:
            passing.append({"score": gate_score, "attempt": attempt, "brief": brief, "raw": raw, "stats": stats,
                            "stats_audio": stats_audio, "mastered": mastered})
            if len(passing) >= best_of:
                break
    if not passing and ship_best_held():
        # every song is published (Anchit, 2026-11-21: "ensure all songs like Sky Belongs To
        # Nobody etc are published"): when no take passes, the best take that is still a real,
        # original record goes out instead of nothing
        best_held = pick_best_held(held_takes)
        if best_held is not None:
            if best_held["mastered"] is None:
                best_held["mastered"] = master_take(profile, best_held["raw"], out_dir / f"take-{best_held['attempt']}")
            entry = next(a for a in attempts_log if a["attempt"] == best_held["attempt"])
            entry["shipped_held"] = True
            entry["warn"] = [*entry["warn"], f"published as the best held take: {'; '.join(best_held['fails'][:4])}"]
            log(f"make: no take passed; publishing the best held take {best_held['attempt'] + 1} "
                f"(gate score {best_held['score']}): {best_held['fails'][:4]}")
            passing.append(best_held)
    if not passing:
        keep_takes(out_dir, held_takes)
        if gate_on or any(a.get("song_gate") for a in attempts_log):
            raise SongGateHeld(f"no take passed the song gate in {len(take_s)} take{'' if len(take_s) == 1 else 's'}",
                               attempts_log)
        raise QualityError(f"track failed QC after {len(take_s)} attempts: {attempts_log}")
    if len(passing) < best_of and not all(p["stats"].get("engine") == "fixture" for p in passing):
        keep_takes(out_dir, held_takes + passing)
        raise SongGateHeld(f"only {len(passing)} of {best_of} required takes passed; not releasing a first-pass compromise",
                           attempts_log)
    best = max(passing, key=lambda c: (c["score"], -c["attempt"]))
    brief, raw, stats, stats_audio = best["brief"], best["raw"], best["stats"], best["stats_audio"]
    brief["best_of_required"] = best_of
    for a in attempts_log:
        a["chosen"] = a["attempt"] == best["attempt"]
    if len(passing) > 1:
        log(f"make: {len(passing)} takes passed; keeping take {best['attempt'] + 1} (gate score {best['score']})")
    # the shipped take last, so every reader of attempts[-1] reads the take that went out
    attempts_log.append(attempts_log.pop(next(i for i, a in enumerate(attempts_log) if a["chosen"])))
    chosen = best["mastered"]

    # a song that sings a hook is called by its hook; a name from the word list is the
    # fallback, not the default ("Welcome to Project Mayhem" x6 is why that one is Project Mayhem)
    lyrics = stats.get("lyrics")
    from_songbook = (brief.get("title_check") or {}).get("source") == "songbook" or bool(brief.get("model"))
    hook = hook_title(lyrics) if (brief_fn is None and not from_songbook) else None
    used = {d.get("title", "").lower() for d in hist} | {t.lower() for t in profile.artist["existing_titles"]}
    if hook and hook.lower() not in used and (brief.get("title_check") or {}).get("source") != "songbook":
        log(f"title from the hook: {hook!r} (was {brief['title']!r})")
        brief["title_generated"], brief["title"] = brief["title"], hook
    # ACE-Step renders from brief['lyrics'] without echoing lyrics back in stats; keep the written
    # sheet in lyrics_sung so karaoke alignment (lyrics.snap_to_sheet) and catalog.json receive it
    brief["lyrics_sung"] = lyrics or (brief.get("lyrics") if brief.get("arrangement") != "instrumental" else None)
    brief["hook"] = hook

    # the model treats BPM as guidance; publish the tempo the track actually has
    est = stats_audio.get("bpm_est")
    est = same_octave(est, brief["bpm"]) if est else est
    ours = bool(stats.get("room"))                   # written, not guessed: tempo and key are what the sheet says
    if est and not ours and abs(est - brief["bpm"]) > 1.0:
        log(f"tempo landed at {est} BPM (asked {brief['bpm']}); metadata follows the audio")
        brief["bpm_requested"] = brief["bpm"]
        brief["bpm"] = int(round(est))
        brief.update(describe(profile, brief))

    # same for the key: the model takes it as a hint, so publish what it actually played
    heard = None if ours else estimate_key(decode(raw).mean(axis=1))
    if heard:
        key, confidence = heard
        brief["key_confidence"] = confidence
        if confidence < 0.25:
            attempts_log[-1]["warn"] = list(attempts_log[-1].get("warn") or []) + \
                ["key is not clearly audible; kept the requested one"]
        elif key != brief["key"]:
            log(f"key landed on {key} (asked {brief['key']}); metadata follows the audio")
            brief["key_requested"] = brief["key"]
            brief["key"] = key
            brief.update(describe(profile, brief))

    if audio_only:
        return finish_audio(profile, brief, stats_audio, stats, attempts_log, out_dir, chosen)
    return finish(profile, brief, raw, stats_audio, stats, attempts_log, out_dir, art_mode, mastered=chosen)


def finish_audio(profile: Profile, brief: dict, stats_audio: dict, stats: dict, attempts_log: list,
                 out_dir: Path, mastered: dict) -> dict:
    """The Music Studio's output: the gated, mastered song as MP3 and FLAC with its brief and
    every take's verdict; no cover, video or release (those belong to a drop)."""
    master_wav = out_dir / "master.wav"
    if Path(mastered["master_wav"]) != master_wav:
        shutil.copy(mastered["master_wav"], master_wav)
    base = slug(brief["title"]) or "song"
    mp3, flac = out_dir / f"{base}.mp3", out_dir / f"{base}.flac"
    encode_flac(master_wav, flac)
    encode_mp3(master_wav, mp3, tags={"title": brief["title"], "artist": profile.artist["name"],
                                      "genre": brief.get("lane_name", ""), "TBPM": str(int(brief["bpm"]))})
    meta = {"title": brief["title"], "genre": brief.get("lane_name"), "genre_line": brief.get("genre_line"),
            "lane": brief.get("lane"), "bpm": brief["bpm"], "key": brief.get("key"),
            "duration_s": round(float(stats_audio.get("duration_s") or brief["duration_s"]), 1),
            "arrangement": brief.get("arrangement"), "caption": brief.get("caption"), "lyrics": brief.get("lyrics"),
            "lyrics_sung": brief.get("lyrics_sung"), "mp3": mp3.name, "flac": flac.name,
            "loudness": mastered.get("loud"), "qc": {"attempts": attempts_log}}
    write_json(out_dir / "studio.json", meta)
    log(f"studio: {brief['title']!r} ({brief.get('lane_name')}, {brief['bpm']} BPM) -> {mp3.name}")
    return meta


def finish(profile: Profile, brief: dict, raw: Path, stats_audio: dict, stats: dict,
           attempts_log: list, out_dir: Path, art_mode: str | None, mastered: dict | None = None) -> dict:
    """Master (unless the take was mastered for the song gate already), cut the Short, draw the
    cover, render the video, write the drop files."""
    base = asset_base(profile, brief)
    master_wav = out_dir / "master.wav"
    mastered = mastered or master_take(profile, raw, out_dir / "take")
    if Path(mastered["master_wav"]) != master_wav:
        shutil.copy(mastered["master_wav"], master_wav)
    finish_info, loud = mastered["finish_info"], mastered["loud"]
    mp3 = out_dir / f"{base}.mp3"
    flac = out_dir / f"{base}.flac"
    encode_flac(master_wav, flac)

    master_audio = decode(master_wav)
    # the words come after the master: the copy quotes where the record actually breathes
    brief["arc"] = arc(master_audio)
    brief["copy"] = write_copy(profile, brief, brief["arc"])
    brief.update(describe(profile, brief))

    mended_spans = (attempts_log[-1].get("mended_spans") or ()) if attempts_log else ()
    start, length = best_window(master_audio, int(brief["bpm"]), float(brief["short_s"]), avoid_spans=mended_spans)
    short_wav = out_dir / "short.wav"
    cut(master_wav, short_wav, start, length, fade_in=0.02)
    # the Short pulses on the beat, so lock it to the beat grid of this cut
    beat_offset = beat_phase(decode(short_wav).mean(axis=1), float(brief["bpm"]))

    fam = profile.family(brief["family"])
    # the art is drawn from this song's own audio (anchor/soundart.py), in its genres' visual
    # language; a cover or a thumbnail that comes too close to one already out is redrawn
    sound = song_picture(profile, brief, master_audio)
    covers_dir, thumbs_dir = ART_SITE / "covers", ART_SITE / "thumbs"
    tries = []   # every draw, kept for the ledger: variant, how close it came, to which picture
    def draw(variant: int):
        base_img = sound(variant) if sound else None
        # the thumbnail's layout follows the redraw too (video.mirror_layout)
        brief["art_seed"] = int(brief["seed"]) + variant
        made = make_cover(fam, {**brief, "seed": int(brief["seed"]) + variant}, profile.artist["name"], out_dir,
                          art_mode, sound_base=base_img)
        d, t = nearest_cover(out_dir / "cover.jpg", covers_dir)
        td, tt = thumb_distance(out_dir, brief, profile, thumbs_dir)
        return made, d, t, td, tt

    for variant in range(ART_TRIES):
        art, dist, twin, tdist, ttwin = draw(variant)
        ok = dist >= COVER_MIN_DISTANCE and tdist >= COVER_MIN_DISTANCE
        tries.append({"variant": variant, "seed": int(brief["seed"]) + variant, "nearest": twin, "distance": dist,
                      "thumb_nearest": ttwin, "thumb_distance": tdist, "ok": ok})
        if ok:
            break
        log(f"art too close (cover {dist:.0f} to {twin}, thumbnail {tdist:.0f} to {ttwin}; limit {COVER_MIN_DISTANCE}); "
            f"redrawing variant {variant + 1}")
    else:
        # The cover is the song's own picture and must clear the limit. The thumbnail is that picture
        # inside one fixed layout (title, hologram, stage), so against 130 earlier thumbnails no draw
        # may reach 84 even when the art is new: 2026-11-29 lost a finished song with covers at 88 to
        # 97 and thumbnails at 58 to 80. The draw whose thumbnail is furthest from every other one is
        # used, as long as it is no look-alike (THUMB_MIN_DISTANCE; the look-alikes of 11-21 were 35).
        fit = [t for t in tries if t["distance"] >= COVER_MIN_DISTANCE and t["thumb_distance"] >= THUMB_MIN_DISTANCE]
        if not fit:
            # nothing after the render stops a finished song (Anchit, 2026-11-29: "ensure that all
            # checks will never fail during or after song rendering"): the most different draw of
            # all is used and the ledger says how close it came
            fit = tries
            log(f"art: no draw cleared both limits in {ART_TRIES}; using the most different one")
        best = max(fit, key=lambda t: (min(t["distance"], t["thumb_distance"]), t["thumb_distance"], t["distance"]))
        art, dist, twin, tdist, ttwin = draw(best["variant"])
        best["ok"] = True
        log(f"art: variant {best['variant']} used, the furthest thumbnail of {ART_TRIES} draws "
            f"(cover {dist:.0f} to {twin}, thumbnail {tdist:.0f} to {ttwin})")
    art["nearest"] = {"id": twin, "distance": dist, "thumb_id": ttwin, "thumb_distance": tdist}
    art["tries"] = tries
    cover_named = out_dir / f"{base}-cover.jpg"
    shutil.copy(out_dir / "cover.jpg", cover_named)

    # tagged only now the cover exists: a downloaded track should show its own title,
    # artist and artwork in every player, not a filename over a blank square
    encode_mp3(master_wav, mp3, tags={
        "title": brief["title"],
        "artist": profile.artist["name"],
        "album_artist": profile.artist["name"],
        "album": profile.artist["name"],
        "date": brief["date"],
        "genre": ", ".join(x for x in (brief.get("family_name"), brief.get("lane_name")) if x),
        "TBPM": str(int(brief["bpm"])),
        "comment": f"{brief.get('key', '')} - {int(brief['bpm'])} BPM",
        "WOAR": "https://anchor.anchit-tandon.com/",
    }, cover=out_dir / "cover_600.jpg")

    mp4 = out_dir / f"{base}-short.mp4"
    # its own visual world, never the one the last songs had (Anchit, 2026-11-11: "ensure unique
    # different types of visuals in videos - all have the same style")
    from . import scenes
    if brief.get("visual_world") not in scenes.WORLDS:
        try:
            done = catalog.history(catalog.load(CATALOG_PATH))
        except Exception:                 # noqa: BLE001 - no catalogue: any world will do
            done = []
        day, slot = split_drop_id(brief["id"]) if brief.get("id") else (brief.get("date", ""), 1)
        # songs of earlier days only: today's other slots are being made right now
        recent = [d.get("visual_world") for d in sorted(done, key=lambda d: d.get("id", ""))
                  if d.get("visual_world") and not str(d.get("id", "")).startswith(day)]
        brief["visual_world"] = scenes.pick_world(seed_from("anchor-world", day) % 1000, recent, slot)
    log(f"video: visual world {brief['visual_world']!r}")
    if brief["visual_world"] == "hologram":
        video = render_short(out_dir / "cover_1080.jpg", short_wav, mp4, fam, brief,
                             profile.artist["name"], profile.artist["handle"], out_dir / "video-work",
                             beat_offset=beat_offset)
    else:
        from .ledger import clean_title
        sw = out_dir / "short-scene"
        sw.mkdir(parents=True, exist_ok=True)
        video = scenes.render_scene_video(scenes.square(out_dir / "cover_1080.jpg", sw / "tex.jpg"), short_wav, mp4,
                                          fam.accent, scenes.song_sections(short_wav, float(brief["bpm"]), beat_offset),
                                          clean_title(brief["title"]), brief.get("lane_name", ""), sw,
                                          bpm=float(brief["bpm"]), beat_offset=beat_offset, vertical=True,
                                          world=brief["visual_world"])
    poster_frame(mp4, out_dir / "poster.jpg", min(3.0, length / 2))
    lane = profile.lane(brief["lane"])
    # the 16:9 frame sets its own type over the raw art; the 9:16 shows the finished cover
    lines = lyrics.lines_for(mp3, out_dir / "lyrics", brief.get("lyrics_sung"), brief.get("title"))   # [] for an instrumental
    full = render_full(out_dir / "cover_art_raw.jpg", out_dir / "cover.jpg", mp3, out_dir, base, brief,
                       genre_phrase(lane), profile.artist["name"], accent=fam.accent, fam=fam,
                       cover_1080=out_dir / "cover_1080.jpg", handle=profile.artist["handle"], lines=lines)

    meta = {
        "brief": brief,
        "qc": {"audio": stats_audio, "attempts": attempts_log, "warnings": attempts_log[-1]["warn"],
               "passing_takes": sum(1 for a in attempts_log if a.get("ok")),
               "required_passing_takes": int(brief.get("best_of_required") or 1)},
        "craft": {"finish": {k: v for k, v in finish_info.items() if k not in ("before", "after")},
                  "before": {k: v for k, v in finish_info["before"].items() if k != "breakdowns"} | {"breakdowns": finish_info["before"]["breakdowns"]},
                  "after": {k: v for k, v in finish_info["after"].items() if k != "breakdowns"} | {"breakdowns": finish_info["after"]["breakdowns"]}},
        "loudness": loud,
        "engine": stats,
        "art": art,
        "short_window": {"start_s": start, "length_s": length, "beat_offset_s": beat_offset},
        "video": video,
        "full": full,
        "files": {"base": base, "mp3": mp3.name, "flac": flac.name, "short": mp4.name,
                  "full_169": full["full_169"]["file"], "full_916": full["full_916"]["file"],
                  "thumbnail": full["thumbnail"],
                  "cover": cover_named.name, "cover_600": "cover_600.jpg", "poster": "poster.jpg"},
        "made_at": iso(utcnow()),
    }
    write_json(out_dir / "meta.json", meta)
    (out_dir / "release_notes.md").write_text(release_notes(profile, meta), encoding="utf-8")
    log(f"made {base}: short {video['duration']:.1f}s, {video['size_bytes'] / 1e6:.1f} MB, "
        f"master {loud['after']['input_i']} LUFS")
    return meta


def make_from_queue(profile: Profile, day: str, out_dir: Path, queued: dict, *,
                    art_mode: str | None = None, hist: list | None = None,
                    catalog_path: Path = CATALOG_PATH) -> dict:
    """Release a queued track only after the same hard QC used for generated masters."""
    src = Path(queued["file"])
    if lyric_dupes.review_held(profile, queued.get("title"), _title_from(src.name)):
        raise SongGateHeld("awaiting alternate-take review", [{"fail": ["awaiting alternate-take review"]}])
    raw = out_dir / f"queued{src.suffix.lower()}"
    shutil.copy(src, raw)
    audio = decode(raw)
    stats_audio = analyze(audio)
    brief = make_brief(profile, day, hist or [], 0)
    if not queued.get("theme"):
        brief.update(theme="queue", theme_name=queued["title"], theme_idea="", form="own")
        brief.pop("vocal_style", None)

    check = originality.checker()
    if queued.get("source") == "suno" or queued.get("suno_id"):
        queued = {**queued, "keep_title": True}
    if not queued.get("keep_title") and check is not None and check(queued["title"]):
        log(f"queue: {queued['title']!r} is already a song elsewhere; releasing it as {brief['title']!r}")
        brief["suno_title"] = queued["title"]
    else:
        brief["title"] = queued["title"]

    brief["duration_s"] = stats_audio["duration_s"]
    brief["source"], brief["source_file"] = "queue", src.name
    if not queued.get("lane") and queued.get("tags"):
        from . import sunopost
        queued = {**queued, "lane": sunopost.guess_lane(profile, queued["tags"])}
    if queued.get("lane"):
        lane = profile.lane(queued["lane"])
        brief.update(lane=lane.id, lane_name=lane.name, genre_group=lane.group or "any",
                     genre_line=lane.genre_line, style_line=lane.style_line)
    if queued.get("theme"):
        from . import themes
        t = next((t for t in themes.load() if t.id == queued["theme"]), None)
        if t:
            brief.update(theme=t.id, theme_name=t.name, theme_idea=t.idea)
        from . import songbook
        song = songbook.find(queued["theme"])
        if song is not None:
            brief.update(theme=song.id, theme_name=song.title, theme_idea=song.about, form=song.form,
                         vocal_style=song.voice)

    instrumental = bool(queued.get("instrumental"))
    lyrics = str(queued.get("lyrics") or "").strip()
    brief["instrumental"] = instrumental
    brief["arrangement"] = "instrumental" if instrumental else (
        "club" if profile.lane(brief["lane"]).voice == "chant" else "song")
    brief["lyrics"] = lyrics
    brief["lyrics_sung"] = lyrics or None
    brief["best_of_required"] = 1
    if queued.get("caption"):
        brief["caption"] = queued["caption"]
    if queued.get("style"):
        brief["video_style"] = queued["style"]
    if queued.get("suno_id"):
        brief["cinematic_id"] = queued["suno_id"]
    if queued.get("overrides"):
        brief["overrides"] = {k: v for k, v in queued["overrides"].items() if v}

    est = stats_audio.get("bpm_est")
    if est:
        brief["bpm"] = int(round(est))
    heard_key = estimate_key(audio.mean(axis=1))
    if heard_key and heard_key[1] >= 0.25:
        brief["key"], brief["key_confidence"] = heard_key[0], heard_key[1]
    brief.update(describe(profile, brief))

    failures, warnings = [], []
    if stats_audio.get("duration_s", 0) < 120:
        failures.append(f"track is {stats_audio.get('duration_s', 0):.1f}s; a full release needs at least 120s")
    ok, quality_fails, quality_warns = quality_gate(stats_audio, brief)
    warnings.extend(quality_warns)
    if not ok:
        failures.extend(quality_fails)

    heard = {"heard": None, "notes": [], "misheard": [], "variant": [], "checked": False, "coverage": None}
    if not instrumental:
        if not lyrics:
            failures.append("queued vocal track has no lyric sheet; cannot verify the words")
        elif not lyriccheck.enabled():
            failures.append("lyric recogniser is disabled; vocal release cannot be verified")
        else:
            heard = lyriccheck.check(raw, lyrics, queued.get("title"))
            if not heard.get("checked"):
                failures.append("lyric recogniser unavailable; vocal release cannot be verified")
            if heard.get("notes"):
                failures.append("sings production notes: " + "; ".join(heard["notes"][:4]))
            if heard.get("misheard"):
                failures.append("title sung incorrectly: " + ", ".join(heard["misheard"]))
            coverage = heard.get("coverage")
            if coverage is None or coverage < lyriccheck.COVERAGE_MIN:
                failures.append(f"only {round((coverage or 0) * 100)}% of the written lyrics were heard; "
                                f"{round(lyriccheck.COVERAGE_MIN * 100)}% is required")
            if heard.get("variant"):
                warnings.append("title pronunciation variants: " + ", ".join(heard["variant"]))

    match = lyric_dupes.matching_lyrics(lyrics or heard.get("heard"), hist or [], exclude_id=day)
    if match:
        failures.append(f"lyrics match {match.get('title') or match.get('id')}")
    similarity, twin, score = check_audio(raw, catalog_path, out_dir / "unique-audio")
    if twin and (is_same_record(score) or sounds_alike(score)):
        failures.append(f"sounds too much like released drop {twin} "
                        f"(envelope {score['envelope']:.2f}, sequence {score['sequence']:.2f})")

    attempt = {
        "attempt": 0, "seed": brief["seed"], "ok": not failures, "fail": failures, "warn": warnings,
        "source": src.name, "heard": (heard.get("heard") or "")[:600] or None,
        "words_heard": heard.get("coverage"),
        "lyric_check": {"checked": bool(heard.get("checked")), "coverage": heard.get("coverage"),
                        "notes": heard.get("notes") or [], "misheard": heard.get("misheard") or []},
        "nearest_audio": {"id": twin, "similarity": round(similarity, 3),
                          "envelope": round(score["envelope"], 3), "sequence": round(score["sequence"], 3)},
    }
    attempts_log = [attempt]
    if failures:
        raise SongGateHeld("; ".join(failures[:5]), attempts_log)

    mastered = master_take(profile, raw, out_dir / "take-queue")
    hard = brief.get("genre_group") == "hardtech"
    gate = gate_take(mastered, "queue", hard=hard)
    if gate is not None:
        attempt["song_gate"] = gate_note(gate, hard=hard)
        if gate["verdict"] != "PASS":
            attempt["ok"] = False
            attempt["fail"] = [*attempt["fail"], *(f"song gate: {r}" for r in songgate.reasons(gate))]
            raise SongGateHeld("; ".join(attempt["fail"][:5]), attempts_log)
    attempt["chosen"] = True
    meta = finish(profile, brief, raw, stats_audio,
                  {"engine": "queue", "source_file": src.name}, attempts_log, out_dir, art_mode, mastered=mastered)
    mark_done(src, src.parent / "done")
    return meta

def release_notes(profile: Profile, meta: dict) -> str:
    b, q = meta["brief"], meta["qc"]["audio"]
    return "\n".join([
        f"## {b['title']}",
        "",
        f"**{profile.artist['name']}** · {b['lane_name']} · {b['bpm']} BPM · {b['key']}",
        "",
        f"- Genre: {b['genre_line']}",
        f"- Style: {b['style_line']}",
        f"- Visual family: {b['family_name']}",
        f"- Master loudness: {meta['loudness']['after']['input_i']} LUFS, true peak {meta['loudness']['after']['input_tp']} dBTP",
        f"- Engine: ACE-Step 1.5 ({meta['engine'].get('model', 'acestep')}) via acestep.cpp "
        f"(seed {b['seed']}), tempo estimate {q.get('bpm_est')} BPM",
        f"- Cover: {meta['art']['source']}",
        "",
        "Made with AI-assisted music tools (ACE-Step 1.5, MIT licence).",
    ]) + "\n"


# ---------------------------------------------------------------------- publish
NEEDS_YT = "needs youtube credentials"
NEEDS_YT_NOTE = ("Buffer publishes YouTube Shorts only; full-length videos go up once YT_CLIENT_ID, "
                 "YT_CLIENT_SECRET and YT_REFRESH_TOKEN are set")



def _approved_acestep_model(model: str) -> bool:
    """Production approves the 4B XL GPU models and the 2B real-CFG CPU SFT/base models, never turbo."""
    m = (model or "").lower()
    if not m or "turbo" in m:
        return False
    return any(tag in m for tag in ("xl", "acestep-v15-sft", "acestep-v15-base"))


def release_blockers(meta: dict) -> list[str]:
    """Hard publication checks; a rendered artifact is not automatically a releasable record."""
    blockers = []
    brief = meta.get("brief") or {}
    engine = meta.get("engine") or {}
    engine_name = engine.get("engine") if isinstance(engine, dict) else str(engine)
    model = str(engine.get("model") or "").lower() if isinstance(engine, dict) else ""
    if engine_name == "acestep_cpp":
        if not _approved_acestep_model(model):
            blockers.append(f"unapproved renderer model {model or 'unknown'}; production requires an approved real-CFG DiT")
    elif engine_name != "queue":
        blockers.append(f"unapproved production engine {engine_name or 'unknown'}")
    if float(brief.get("duration_s") or 0) < 120:
        blockers.append("full release is shorter than 120 seconds")

    qc = meta.get("qc") or {}
    attempts = qc.get("attempts") or []
    chosen = next((a for a in attempts if a.get("chosen")), attempts[-1] if attempts else {})
    if not chosen:
        blockers.append("no recorded QC attempt")
        return blockers
    if not chosen.get("ok"):
        blockers.append("selected take did not pass QC")
    gate = chosen.get("song_gate") or {}
    if gate.get("verdict") != "PASS":
        blockers.append("song gate did not record PASS")
    nearest = chosen.get("nearest_audio") or {}
    if max(float(nearest.get("envelope") or 0), float(nearest.get("sequence") or 0)) >= 0.60:
        blockers.append("selected take is too similar to an existing release")

    if brief.get("arrangement") != "instrumental":
        lyric = chosen.get("lyric_check") or {}
        if not lyric.get("checked"):
            blockers.append("vocal take has no completed lyric-recognition check")
        coverage = lyric.get("coverage")
        if coverage is None or float(coverage) < lyriccheck.COVERAGE_MIN:
            blockers.append("vocal lyric coverage is below the release threshold")
        if lyric.get("notes") or lyric.get("misheard"):
            blockers.append("vocal take contains production notes or a misheard title")

    if engine_name == "acestep_cpp":
        # one take that passes every check is enough (Anchit, 2026-12-23: "One good take, post by itself")
        required = max(1, int(qc.get("required_passing_takes") or brief.get("best_of_required") or 1))
        passing = int(qc.get("passing_takes") or sum(1 for a in attempts if a.get("ok")))
        if passing < required:
            blockers.append(f"only {passing} passing take(s); {required} required")
    return blockers


def catalog_release_blockers(drop: dict) -> list[str]:
    """A compact readiness check for a catalogue row after its full meta.json is gone."""
    blockers = []
    engine = drop.get("engine") or {}
    name = engine.get("name") or engine.get("engine") or ""
    model = str(engine.get("model") or "").lower()
    if name == "acestep_cpp":
        if not _approved_acestep_model(model):
            blockers.append(f"unapproved renderer model {model or 'unknown'}; production requires an approved real-CFG DiT")
    elif name != "queue":
        blockers.append(f"unapproved production engine {name or 'unknown'}")
    if float(drop.get("duration_s") or 0) < 120:
        blockers.append("full release is shorter than 120 seconds")
    qc = drop.get("qc") or {}
    required = max(1, int(qc.get("required_passing_takes") or drop.get("best_of_required") or 1))
    passing = int(qc.get("passing_takes") or 0)
    if int(qc.get("attempt_count") or 0) < 1:
        blockers.append("no recorded QC attempt")
    if passing < required:
        blockers.append(f"only {passing} passing take(s); {required} required")
    if not drop.get("instrumental") and drop.get("arrangement") != "instrumental":
        if not qc.get("lyric_checked"):
            blockers.append("vocal take has no completed lyric-recognition check")
        coverage = qc.get("lyric_coverage")
        if coverage is None or float(coverage) < lyriccheck.COVERAGE_MIN:
            blockers.append("vocal lyric coverage is below the release threshold")
    return blockers


def publish(profile: Profile, drop_dir: Path, media_url: str, *, dry_run: bool = False,
            now: bool = False, site_only: bool = False, reel_url: str | None = None,
            short_url: str | None = None, require_youtube: bool = False) -> dict:
    """Every day, three posts from one record: the full 16:9 track to YouTube as a song
    video, the strongest 45 s to YouTube as a Short (the preview), and the 9:16 full track
    to Instagram as a Reel.

    ``media_url`` is the public URL of the 16:9 file, ``short_url`` of the 45 s 9:16 cut,
    ``reel_url`` of the full 9:16. Each post failing is recorded and re-raised after the
    others have been tried, so one outage never blocks another.
    """
    meta = read_json(drop_dir / "meta.json")
    brief = meta["brief"]
    if require_youtube:
        blockers = release_blockers(meta)
        if blockers:
            raise BufferError("release blocked by mandatory audio/lyric QC: " + "; ".join(blockers))
    yt = profile.youtube
    post_at = datetime.fromisoformat(brief["post_at"].replace("Z", "+00:00"))
    # go_live = "when_ready" (Anchit, 2026-10-26): every song goes public the moment it is uploaded,
    # not at its slot time; "scheduled" keeps the post times
    when_ready = str(profile.schedule.get("go_live", "scheduled")) == "when_ready"
    due = None if (now or when_ready) else schedule_for(post_at)
    from .seo import genre_free_title
    brief["youtube_title"] = genre_free_title(brief["youtube_title"])
    yt_common = dict(title=genre_free_title(brief["youtube_title"]), description=brief["description"], video_url=media_url,
                     due_at=due, category_id=str(yt["category_id"]), privacy=yt["privacy"],
                     ai_generated=bool(yt["ai_generated"]), notify=bool(yt["notify_subscribers"]))
    # the Short: same title, the preview copy, the same slot; a 45 s vertical file is a Short
    # on YouTube's side, no flag needed. Subscribers are told once, by the full track.
    short_common = {**yt_common, "description": brief.get("description_short") or brief["description"],
                    "video_url": short_url or "", "notify": False}
    ig_common = dict(caption=brief.get("caption_instagram") or brief["description"], video_url=reel_url or "",
                     due_at=due, ai_generated=bool(yt["ai_generated"]))
    result = {"dry_run": dry_run, "site_only": site_only, "created_at": iso(utcnow()), "youtube": None,
              "youtube_short": None, "instagram": None}
    if dry_run or (site_only and not require_youtube):
        result["payload"] = {"youtube": build_post_input("NOT_SENT", **yt_common),
                             "youtube_short": build_post_input("NOT_SENT", **{**short_common, "video_url": short_url or "https://not-sent"}),
                             "instagram": build_reel_input("NOT_SENT", **{**ig_common, "video_url": reel_url or "https://not-sent"})}
        result["status"] = "dry-run" if dry_run else "released"
        write_json(drop_dir / "publish.json", result)
        log("publish: " + ("dry run" if dry_run else "site-only release (BUFFER_API_KEY not set)")
            + ", nothing sent to Buffer")
        return result

    source_title = _title_from(brief["source_file"]) if brief.get("source_file") else None
    if lyric_dupes.review_held(profile, brief.get("title"), brief.get("suno_title"), source_title):
        result.update(status="error", error="awaiting alternate-take review")
        write_json(drop_dir / "publish.json", result)
        raise BufferError(result["error"])
    history = catalog.load(CATALOG_PATH, profile).get("drops", [])
    match = lyric_dupes.matching_lyrics(brief.get("lyrics_sung") or brief.get("lyrics"), history,
                                       exclude_id=brief.get("id"))
    if match:
        result.update(status="error", error=f"lyrics match {match.get('title') or match.get('id')}")
        write_json(drop_dir / "publish.json", result)
        raise BufferError(result["error"])

    key = env("BUFFER_API_KEY") or ""
    buf = Buffer(key) if key else None
    errors = []
    ch = None
    if require_youtube:
        result["require_youtube"] = True
        for earlier in (catalog.load(CATALOG_PATH, profile).get("drops") or []):
            if earlier.get("id") != brief.get("id") or earlier.get("seed") != brief.get("seed"):
                continue
            delivery = earlier.get("youtube_delivery") or {}
            for role, status_field in (("youtube", "status"), ("youtube_short", "short_status")):
                post = delivery.get(role) or {}
                if post.get("post_id") and not post.get("error") and earlier.get(status_field) not in ("error", "failed", "removed"):
                    result[role] = post
            if earlier.get("instagram_status") == "sent" and earlier.get("instagram_url"):
                result["instagram"] = {"status": "sent", "external_link": earlier["instagram_url"]}
            break
    if youtube_configured():
        # the channel's own credentials: upload from disk, with tags, thumbnail, playlist and
        # a scheduled publish time; the Short then links the full track by id
        publish_at = due
        short_sender = None
        if buf and short_url and profile.youtube.get("shorts_via", "buffer") == "buffer":
            # the Short through Buffer: it posts to YouTube without our API quota, which halves
            # what a song costs and lets the channel carry more songs a day (anchor/quota.py)
            def short_sender(description: str) -> dict:
                media = verify_media_url(short_url, expect_min_bytes=int(meta["video"]["size_bytes"] * 0.9))
                chan = buf.youtube_channel(profile.artist["youtube_channel_id"], env("BUFFER_CHANNEL_ID"))
                post = buf.create_short(chan["id"], **{**short_common, "description": description, "video_url": media["url"]})
                status = str(post.get("status") or "").lower()
                if not post.get("id") or status in ("error", "failed", "rejected", "removed") or post.get("error"):
                    reason = post.get("error") or post.get("message") or status or "no post id returned"
                    raise BufferError(f"Buffer rejected the YouTube Short: {reason}")
                log(f"publish: YouTube Short {post['id']} via Buffer, {post.get('status')} due {post.get('dueAt')}")
                return {"post_id": post["id"], "status": post.get("status"), "due_at": post.get("dueAt"),
                        "external_link": post.get("externalLink"), "error": post.get("error"),
                        "channel": {"id": chan["id"], "name": chan.get("name")}, "media": media, "via": "buffer"}
        publish_youtube_api(profile, drop_dir, meta, brief, publish_at, result, errors, short_sender=short_sender)
    elif buf:
        # Buffer publishes YouTube Shorts only (support.buffer.com, checked 2026-09-27): a
        # full-length video sent through it never reaches the channel. The full video waits for
        # the channel's own credentials; it is on the site and in the release meanwhile.
        if not result["youtube"]:
            result["youtube"] = {"status": NEEDS_YT, "error": None, "via": None, "note": NEEDS_YT_NOTE}
            log(f"publish: full video not sent: {NEEDS_YT_NOTE}")
        if not result["youtube_short"]:
            if not short_url:
                errors.append("youtube short: no Short to send, and Buffer can post nothing else to YouTube")
                result["youtube_short"] = {"error": errors[-1]}
            else:
                try:
                    media = verify_media_url(short_url, expect_min_bytes=int(meta["video"]["size_bytes"] * 0.9))
                    short_common["video_url"] = media["url"]
                    ch = ch or buf.youtube_channel(profile.artist["youtube_channel_id"], env("BUFFER_CHANNEL_ID"))
                    post = buf.create_short(ch["id"], **short_common)
                    status = str(post.get("status") or "").lower()
                    if not post.get("id") or status in ("error", "failed", "rejected", "removed") or post.get("error"):
                        reason = post.get("error") or post.get("message") or status or "no post id returned"
                        raise BufferError(f"Buffer rejected the YouTube Short: {reason}")
                    result["youtube_short"] = {"post_id": post["id"], "status": post.get("status"), "due_at": post.get("dueAt"),
                                               "external_link": post.get("externalLink"), "error": post.get("error"),
                                               "channel": {"id": ch["id"], "name": ch.get("name")}, "media": media, "via": "buffer"}
                    log(f"publish: YouTube Short {post['id']} {post.get('status')} due {post.get('dueAt')}")
                except BufferError as exc:
                    errors.append(f"youtube short: {exc}")
                    result["youtube_short"] = {"error": str(exc)[:500]}
    else:
        errors.append("youtube: neither YT_* credentials nor BUFFER_API_KEY are set")
        if not result["youtube"]:
            result["youtube"] = {"error": errors[-1]}
    if require_youtube:
        for role, label in (("youtube", "full video"), ("youtube_short", "Short")):
            post = result[role] or {}
            if not post.get("post_id") or post.get("error") or post.get("status") in ("error", "failed", "removed"):
                errors.append(f"YouTube {label}: no successful upload or accepted scheduled post")
    if reel_url and not result["instagram"] and not buf:
        result["instagram"] = {"status": "not connected", "error": None}
        log("publish: Instagram skipped: BUFFER_API_KEY is not set")
    elif reel_url and not result["instagram"]:
        try:
            media = verify_media_url(reel_url, expect_min_bytes=int(meta["full"]["full_916"]["size_bytes"] * 0.9))
            ig_common["video_url"] = media["url"]
            ch = buf.instagram_channel(env("BUFFER_INSTAGRAM_CHANNEL_ID"))
            post = buf.create_reel(ch["id"], **ig_common)
            result["instagram"] = {"post_id": post["id"], "status": post.get("status"), "due_at": post.get("dueAt"),
                                   "external_link": post.get("externalLink"),
                                   "channel": {"id": ch["id"], "name": ch.get("name")}, "media": media}
            log(f"publish: Instagram reel {post['id']} {post.get('status')} due {post.get('dueAt')}")
            if not due:
                # 2026-11-02: Reels had stopped with nothing on record, because only the create call
                # was kept. Buffer fetches and posts a shareNow Reel within minutes, so wait for the
                # outcome and keep Instagram's own answer (sent with a link, or the error)
                result["instagram"].update(reel_outcome(buf, post["id"]))
            if result["instagram"].get("status") == "error":
                warn(f"Instagram Reel {post['id']} failed in Buffer: {result['instagram'].get('error')}")
        except BufferError as exc:
            if "no Instagram channel connected" in str(exc) or "require notification scheduling" in str(exc):
                # the YouTube posts are the release, so the drop still goes out, but loudly: a silent
                # skip is how the Reels stopped for a week unseen (2026-11-02)
                warn(f"Instagram Reel NOT posted: {exc}. Fix in Buffer: reconnect @anchor_at2803 as an "
                     "Instagram Business or Creator account with automatic publishing")
                result["instagram"] = {"status": "not connected", "error": str(exc)[:500]}
            else:
                errors.append(f"instagram: {exc}")
                result["instagram"] = {"status": "error", "error": str(exc)[:500]}
    # the fields older code and the status page read: the full video's post, or the Short's
    # when the full video could not go out
    y = result["youtube"] or {}
    if not y.get("post_id") and (result["youtube_short"] or {}).get("post_id"):
        y = result["youtube_short"]
    result.update(post_id=y.get("post_id"),
                  status=(y.get("status") if y.get("post_id") else None) or ("error" if errors else y.get("status")),
                  due_at=y.get("due_at"), external_link=y.get("external_link"), error="; ".join(errors) or None)
    write_json(drop_dir / "publish.json", result)
    if errors:
        raise BufferError("; ".join(errors))
    return result


def warn(msg: str) -> None:
    """A GitHub Actions warning: shows on the run's summary page, not only deep in the log.
    The command must start its line, so it is printed bare, then logged with the time."""
    print(f"::warning::{msg}", flush=True)
    log(f"WARNING: {msg}")


def reel_outcome(buf, post_id: str, wait_s: int = 240, every_s: int = 20, sleep=None) -> dict:
    """Polls a Buffer post until Instagram has it (status sent, with its link) or refused it
    (status error, with Buffer's message). Returns only the fields it learned."""
    import time as _time
    sleep = sleep or _time.sleep
    waited = 0
    while True:
        try:
            p = buf.post(post_id)
        except BufferError as exc:
            log(f"publish: Instagram reel {post_id} status check failed: {exc}")
            return {}
        status = p.get("status")
        if status in ("sent", "error") or waited >= wait_s:
            out = {"status": status, "external_link": p.get("externalLink"), "sent_at": p.get("sentAt")}
            if p.get("error"):
                out["error"] = (p["error"].get("message") or str(p["error"]))[:500]
            log(f"publish: Instagram reel {post_id} {status} {p.get('externalLink') or ''}".rstrip())
            return out
        sleep(every_s)
        waited += every_s


def publish_youtube_api(profile: Profile, drop_dir: Path, meta: dict, brief: dict, publish_at: datetime | None,
                        result: dict, errors: list, short_sender=None) -> None:
    """The full track, then the Short, straight to the channel. Each leg fails on its own.
    With ``short_sender`` (Buffer) the Short goes that way first and through the API only if
    Buffer refuses it, so a Buffer outage costs quota, never the Short."""
    yt = profile.youtube
    files = meta["files"]
    api = YouTube()
    common = dict(category_id=str(yt["category_id"]), publish_at=publish_at, privacy=yt["privacy"],
                  ai_generated=bool(yt["ai_generated"]))
    tags = list(brief.get("tags") or [])
    saved_full = result.get("youtube") or {}
    saved_short = result.get("youtube_short") or {}
    full = {"id": saved_full["post_id"], "url": saved_full.get("external_link")} if saved_full else None
    # Recover public uploads from interrupted runs without creating a second copy.
    try:
        from . import dupes
        videos = api.channel_videos(profile.artist["youtube_channel_id"])
        channel = read_json(dupes.CATALOG_PATH.parent / "channel.json", {}) or {}
        catalog = read_json(dupes.CATALOG_PATH, {}) or {}
        known_dupes = dupes.load()
        titles = [brief["youtube_title"]]
        for alt in (brief.get("title"), brief.get("suno_title"), brief.get("title_generated")):
            if alt and alt not in titles:
                titles.append(alt)
        if brief.get("source_file"):
            from .queue import _title_from
            src_title = _title_from(brief["source_file"])
            if src_title and src_title not in titles:
                titles.append(src_title)
        for role, existing, short in (("youtube", saved_full, False), ("youtube_short", saved_short, True)):
            if existing:
                continue
            for title in titles:
                match = dupes.is_reupload(title, videos, channel, known_dupes, catalog=catalog, short=short)
                if match:
                    result[role] = {"post_id": match, "status": "already on the channel",
                                    "external_link": f"https://youtu.be/{match}", "via": "duplicate check"}
                    log(f"publish: {title} already has a {'Short' if short else 'full video'} as {match}")
                    break
        if not full and result.get("youtube"):
            found = result["youtube"]
            full = {"id": found["post_id"], "url": found["external_link"]}
    except Exception as exc:  # noqa: BLE001 - a channel lookup outage must not stop the upload
        log(f"publish: duplicate check skipped: {exc}")
    if not full:
        try:
            full = api.upload(drop_dir / files["full_169"], title=brief["youtube_title"], description=brief["description"],
                              tags=tags, notify=bool(yt["notify_subscribers"]), **common)
            result["youtube"] = {"post_id": full["id"], "status": full["status"], "due_at": full["publish_at"],
                                 "external_link": full["url"], "via": "youtube_api"}
            thumb = drop_dir / files["thumbnail"] if files.get("thumbnail") else None
            from .seo import engagement_comment
            lane_obj = profile.lane(brief["lane"]) if brief.get("lane") else None
            for step, fn in (("thumbnail", lambda: api.set_thumbnail(full["id"], thumb) if thumb and thumb.exists() else None),
                             ("playlist", lambda: api.add_to_playlist(full["id"], playlist_id(yt.get("playlist_url"))) if playlist_id(yt.get("playlist_url")) else None),
                             ("comment", lambda: api.post_comment(full["id"], engagement_comment(brief, lane_obj)) if hasattr(api, "post_comment") else None)):
                try:
                    fn()
                except YouTubeError as exc:      # cosmetic legs: logged, never a failed drop
                    log(f"publish: youtube {step} failed: {exc}")
                    result["youtube"][step + "_error"] = str(exc)[:300]
        except YouTubeError as exc:
            errors.append(f"youtube: {exc}")
            result["youtube"] = {"error": str(exc)[:500], "via": "youtube_api"}
    if result.get("youtube_short") or not files.get("short"):
        return
    try:
        if full and full.get("url"):
            brief["full_video_url"] = full["url"]
            brief["description_short"] = seo_description(profile, brief, "short")
        if short_sender is not None:
            try:
                result["youtube_short"] = short_sender(brief.get("description_short") or brief["description"])
                return
            except BufferError as exc:
                log(f"publish: Short via Buffer failed ({exc}); sending it through the API")
                result["short_buffer_error"] = str(exc)[:300]
        short = api.upload(drop_dir / files["short"], title=genre_free_title(brief["youtube_title"]),
                           description=brief.get("description_short") or brief["description"],
                           tags=[*tags, "shorts"], notify=False, **common)
        result["youtube_short"] = {"post_id": short["id"], "status": short["status"], "due_at": short["publish_at"],
                                   "external_link": short["url"], "via": "youtube_api"}
    except YouTubeError as exc:
        errors.append(f"youtube short: {exc}")
        result["youtube_short"] = {"error": str(exc)[:500], "via": "youtube_api"}


# -------------------------------------------------------------------------- mix
def publish_mix(profile: Profile, mix_dir: Path, media_url: str | None, *, dry_run: bool = False, now: bool = False) -> dict:
    """The mix video to YouTube: the channel's own credentials when set, Buffer otherwise."""
    from . import mix as mixmod
    meta = read_json(mix_dir / "meta.json")
    yt = profile.youtube
    post_at = post_time(profile, meta["date"])
    when_ready = str(profile.schedule.get("go_live", "scheduled")) == "when_ready"
    due = None if (now or when_ready) else schedule_for(post_at)
    result = {"dry_run": dry_run, "created_at": iso(utcnow()), "youtube": None, "error": None}
    if dry_run:
        result["status"] = "dry-run"
        write_json(mix_dir / "publish.json", result)
        return result
    try:
        if youtube_configured():
            api = YouTube()
            same = None
            try:
                videos = api.channel_videos(profile.artist["youtube_channel_id"])
                same = next((v["id"] for v in videos if v.get("privacy") == "public"
                             and (v.get("title") or "").strip().lower() == meta["title"].strip().lower()), None)
            except Exception as exc:  # noqa: BLE001 - duplicate check hiccup never blocks a new mix
                log(f"publish-mix: duplicate check skipped: {exc}")
            if same:
                result["youtube"] = {"post_id": same, "status": "already on the channel",
                                     "external_link": f"https://youtu.be/{same}", "via": "duplicate check"}
                log(f"publish-mix: {meta['title']!r} is already on the channel as {same}; not uploaded again")
            else:
                up = api.upload(mix_dir / meta["files"]["full_169"], title=meta["title"], description=meta["description"],
                                tags=meta["tags"], category_id=str(yt["category_id"]), publish_at=due, privacy=yt["privacy"],
                                ai_generated=bool(yt["ai_generated"]), notify=bool(yt["notify_subscribers"]))
                result["youtube"] = {"post_id": up["id"], "status": up["status"], "due_at": up["publish_at"],
                                     "external_link": up["url"], "via": "youtube_api"}
                for step, fn in (("thumbnail", lambda: api.set_thumbnail(up["id"], mix_dir / meta["files"]["thumbnail"])),
                                 ("playlist", lambda: api.add_to_playlist(up["id"], playlist_id(yt.get("playlist_url"))) if playlist_id(yt.get("playlist_url")) else None)):
                    try:
                        fn()
                    except YouTubeError as exc:
                        log(f"publish-mix: {step} failed: {exc}")
        else:
            # a mix is long-form, and Buffer publishes Shorts only: it waits for the credentials
            result["youtube"] = {"status": NEEDS_YT, "error": None, "via": None, "note": NEEDS_YT_NOTE}
            log(f"publish-mix: not sent: {NEEDS_YT_NOTE}")
    except (BufferError, YouTubeError) as exc:
        result["error"] = str(exc)[:500]
        result["youtube"] = {"error": result["error"]}
    result["status"] = (result["youtube"] or {}).get("status") or ("error" if result["error"] else None)
    write_json(mix_dir / "publish.json", result)
    if result["error"]:
        raise BufferError(result["error"])
    return result


def record_mix(profile: Profile, mix_dir: Path, *, repo: str | None = None, catalog_path: Path = CATALOG_PATH,
               site_dir: Path = SITE, ledger_path: Path | None = None) -> dict:
    from . import mix as mixmod
    ledger_path = ledger_path or catalog_path.parent / "ledger.json"
    meta = read_json(mix_dir / "meta.json")
    pub = read_json(mix_dir / "publish.json", {}) or {}
    cat = catalog.load(catalog_path, profile)
    row = mixmod.record(cat, meta, pub, repo)
    covers = site_dir / "covers"
    covers.mkdir(parents=True, exist_ok=True)
    shutil.copy(mix_dir / meta["files"]["cover_600"], covers / f"{row['id']}.jpg")
    catalog.save(cat, catalog_path)
    book = ledger.load(ledger_path)
    ledger.upsert(book, ledger.mix_entry(profile, meta, pub, row))
    ledger.save(book, ledger_path)
    log(f"record-mix: {row['id']} {row['status']}")
    return row


def keep_thumb(drop_dir: Path, files: dict, site_dir: Path, drop_id: str) -> None:
    """Every published thumbnail is kept (site/thumbs, 480 px) so no later one repeats it."""
    src = drop_dir / (files.get("thumbnail") or "")
    if not files.get("thumbnail") or not src.exists():
        return
    from PIL import Image
    thumbs = site_dir / "thumbs"
    thumbs.mkdir(parents=True, exist_ok=True)
    Image.open(src).convert("RGB").resize((480, 270), Image.LANCZOS).save(thumbs / f"{drop_id}.jpg", quality=85)


# ----------------------------------------------------------------------- record
def record(profile: Profile, drop_dir: Path, *, repo: str | None = None, short_url: str | None = None,
           run_url: str | None = None, catalog_path: Path = CATALOG_PATH, status_path: Path = STATUS_PATH,
           site_dir: Path = SITE, ledger_path: Path | None = None) -> dict:
    ledger_path = ledger_path or catalog_path.parent / "ledger.json"   # lives beside the catalog
    meta = read_json(drop_dir / "meta.json")
    pub = read_json(drop_dir / "publish.json", {}) or {}
    brief, files = meta["brief"], meta["files"]
    tag = f"drop-{brief['id']}"
    covers = site_dir / "covers"
    covers.mkdir(parents=True, exist_ok=True)
    shutil.copy(drop_dir / files["cover_600"], covers / f"{brief['id']}.jpg")
    keep_thumb(drop_dir, files, site_dir, brief["id"])
    status = "dry-run" if pub.get("dry_run") else (pub.get("status") or "made")
    if status == "buffer":   # Buffer's name for a queued post
        status = "scheduled"
    blockers = release_blockers(meta)
    if blockers and status not in ("public", "scheduled", "sent", "released"):
        status = "held"
    drop = {
        **{k: brief[k] for k in ("id", "date", "title", "lane", "lane_name", "bpm", "key", "family",
                                 "family_name", "duration_s", "short_s", "genre_line", "style_line",
                                 "caption", "seed")},
        "visual_world": brief.get("visual_world"),
        "theme": brief.get("theme"),
        "theme_name": brief.get("theme_name"),
        "theme_idea": brief.get("theme_idea"),
        "form": brief.get("form"),
        "shape": brief.get("shape"),
        "groove_variant": brief.get("groove_variant"),
        "energy_type": brief.get("energy_type"),
        "arrangement": brief.get("arrangement"),
        "instrumental": bool(brief.get("instrumental")),
        "best_of_required": int(brief.get("best_of_required") or 1),
        "sound": brief.get("sound"),
        "room": brief.get("room"),                    # the groove and hook later songs must stay clear of
        "engine": {"name": meta["engine"].get("engine"), "steps": meta["engine"].get("steps"),
                   "render_s": meta["engine"].get("total_s"), "threads": meta["engine"].get("threads"),
                   "model": meta["engine"].get("model"), "guidance": meta["engine"].get("guidance"),
                   "source_file": meta["engine"].get("source_file")},
        "cover": f"covers/{brief['id']}.jpg",
        "accent": profile.family(brief["family"]).accent,
        "audio_url": f"https://github.com/{repo}/releases/download/{tag}/{files['mp3']}" if repo else None,
        "release_url": f"https://github.com/{repo}/releases/tag/{tag}" if repo else None,
        "short_url": short_url,                       # GitHub Pages copy: only the last few stay online
        # the release keeps the Short forever, so that is what the website plays
        "video_url": f"https://github.com/{repo}/releases/download/{tag}/{files['short']}" if repo else None,
        "youtube_url": pub.get("external_link"),
        "youtube_short_url": (pub.get("youtube_short") or {}).get("external_link"),
        "instagram_url": (pub.get("instagram") or {}).get("external_link"),
        "instagram_status": (pub.get("instagram") or {}).get("status"),
        "instagram_error": (pub.get("instagram") or {}).get("error"),
        "full_video_url": f"https://github.com/{repo}/releases/download/{tag}/{files['full_169']}" if repo and files.get("full_169") else None,
        "reel_url": f"https://github.com/{repo}/releases/download/{tag}/{files['full_916']}" if repo and files.get("full_916") else None,
        "hook": brief.get("hook"),
        "lyrics": brief.get("lyrics_sung"),
        "buffer_post_id": pub.get("post_id"),
        "buffer_short_post_id": (pub.get("youtube_short") or {}).get("post_id"),
        "youtube_via": (pub.get("youtube") or {}).get("via"),
        "youtube_full_url": (pub.get("youtube") or {}).get("external_link") if (pub.get("youtube") or {}).get("via") == "youtube_api" else None,  # API road: the drop's own full track, so Full videos never adds a second
        "short_status": (pub.get("youtube_short") or {}).get("status"),
        "short_via": (pub.get("youtube_short") or {}).get("via"),
        "short_buffer_failed": bool(pub.get("short_buffer_error")),
        "status": status,
        "error": pub.get("error") or ("; ".join(blockers) if status == "held" else None),
        "release_hold_reason": "; ".join(blockers) if status == "held" else None,
        # a song that went public on upload (go_live = "when_ready") shows when it actually went out
        "post_at": pub.get("due_at") or (pub.get("created_at") if pub.get("status") == "public" else None) or brief["post_at"],
        "qc": {"bpm_est": meta["qc"]["audio"].get("bpm_est"), "lufs": meta["loudness"]["after"]["input_i"],
               "warnings": meta["qc"]["warnings"],
               "passing_takes": meta["qc"].get("passing_takes", 0),
               "required_passing_takes": meta["qc"].get("required_passing_takes", 1),
               "lyric_coverage": next((a.get("lyric_check", {}).get("coverage") for a in meta["qc"].get("attempts", [])
                                       if a.get("chosen")), None),
               "lyric_checked": next((a.get("lyric_check", {}).get("checked") for a in meta["qc"].get("attempts", [])
                                      if a.get("chosen")), False),
               "attempt_count": len(meta["qc"].get("attempts", []))},
        "art_source": meta["art"]["source"],
        "created_at": meta["made_at"],
    }
    if pub.get("require_youtube"):
        drop["youtube_delivery"] = {role: pub.get(role) for role in ("youtube", "youtube_short")}
        full_post = pub.get("youtube") or {}
        full_status = full_post.get("status") or "error"
        drop["status"] = "held" if blockers and full_status not in ("public", "scheduled", "sent") else full_status
        drop["buffer_post_id"] = full_post.get("post_id")
        drop["youtube_url"] = full_post.get("external_link")
        drop["youtube_full_url"] = full_post.get("external_link")
    cat = catalog.load(catalog_path, profile)
    catalog.upsert(cat, drop)
    catalog.save(cat, catalog_path)
    # the ledger keeps what the catalog does not: every attempt, every file, every upload,
    # and why each published field is what it is (read by /ops/)
    book = ledger.load(ledger_path)
    ledger.upsert(book, ledger.build_entry(profile, meta, pub, drop, cat))
    ledger.save(book, ledger_path)
    if catalog.history(cat)[0]["id"] == brief["id"]:  # newest drop becomes the social preview image
        og_card(drop_dir / "cover.jpg", brief["title"], f"{brief['lane_name']}",
                profile.family(brief["family"]).accent, site_dir / "og.jpg", profile.artist["name"])
    next_day = (Date.fromisoformat(brief["date"]) + timedelta(days=1)).isoformat()
    from .util import split_drop_id
    _, slot = split_drop_id(brief["id"])
    slot_times = [profile.schedule["post_time_utc"], *profile.schedule.get("extra_post_times_utc", [])]
    next_slot_at = post_time(profile, f"{brief['date']}-{slot + 1}", slot + 1) if slot < len(slot_times) else post_time(profile, next_day)
    delivery_failed = pub.get("require_youtube") and not quota.drop_complete(drop)
    catalog.update_status(
        status_path,
        last_run={"result": "failed" if delivery_failed else ("dry-run" if status == "dry-run" else "ok"),
                  "stage": "publish" if delivery_failed else "done", "drop_id": brief["id"],
                  "title": brief["title"], "finished_at": iso(utcnow()), "run_url": run_url,
                  "error": pub.get("error") if delivery_failed else None},
        next_post_at=iso(next_slot_at),
        streak=catalog.streak(cat),
        totals={"drops": len(cat["drops"])},
        engine=meta.get("engine"),
        schedule={"post_time_utc": profile.schedule["post_time_utc"],
                  "extra_post_times_utc": list(profile.schedule.get("extra_post_times_utc", []))},
    )
    log(f"record: catalog now has {len(cat['drops'])} drop(s)")
    return drop


# ------------------------------------------------------------------------- sync
# Buffer post id field -> (status field, link field) on the catalog entry
POSTS = {"buffer_post_id": ("status", "youtube_url"), "buffer_short_post_id": ("short_status", "youtube_short_url")}


def sync(profile: Profile, *, limit: int = 20, catalog_path: Path = CATALOG_PATH,
         ledger_path: Path | None = None) -> int:
    """Pull Buffer status (sent/error + YouTube link) for recent drops, full track and Short."""
    ledger_path = ledger_path or catalog_path.parent / "ledger.json"
    key = env("BUFFER_API_KEY")
    api = YouTube() if youtube_configured() else None
    if not key and not api:
        log("sync: neither BUFFER_API_KEY nor YT_* set, skipping")
        return 0
    cat = catalog.load(catalog_path, profile)
    buf = Buffer(key) if key else None
    changed = 0
    for drop in catalog.history(cat)[:limit]:
        touched = False
        for id_field, (status_field, link_field) in POSTS.items():
            if not drop.get(id_field) or (drop.get(status_field) == "sent" and drop.get(link_field)):
                continue
            via = (drop.get("short_via") or drop.get("youtube_via")) if id_field == "buffer_short_post_id" else drop.get("youtube_via")
            try:
                if via == "youtube_api":
                    if not api:
                        continue
                    st = api.video_status(drop[id_field])
                    post = {"status": st.get("status"), "externalLink": f"https://youtu.be/{drop[id_field]}"}
                elif buf:
                    post = buf.post(drop[id_field])
                else:
                    continue
            except (BufferError, YouTubeError) as exc:
                log(f"sync: {drop['id']} {id_field} lookup failed: {exc}")
                continue
            new_status = post.get("status") or drop.get(status_field)
            link = post.get("externalLink") or drop.get(link_field)
            if new_status != drop.get(status_field) or link != drop.get(link_field):
                drop[status_field], drop[link_field] = new_status, link
                if post.get("error") and status_field == "status":
                    drop["error"] = post["error"].get("message")
                touched = True
        if touched:
            catalog.upsert(cat, drop)
            changed += 1
    if changed:
        catalog.save(cat, catalog_path)
        book = ledger.load(ledger_path)
        if ledger.refresh(book, cat):
            ledger.save(book, ledger_path)
    log(f"sync: {changed} drop(s) updated")
    return changed


def fail(stage: str, error: str, run_url: str | None = None, status_path: Path = STATUS_PATH) -> None:
    catalog.update_status(status_path, last_run={"result": "failed", "stage": stage, "error": error[:600],
                                                 "finished_at": iso(utcnow()), "run_url": run_url})


def report_hold(day: str, why: str, stage: str = "song gate", run_url: str | None = None,
                status_path: Path = STATUS_PATH) -> None:
    """A held drop is a day with no song, not a green run: the status page says so.

    2026-12-18: a hold exited 0 with only a warning annotation, so the site's machine room still
    showed the last good run and nothing told Anchit the day had no song.
    """
    catalog.update_status(status_path, last_run={
        "result": "held", "stage": stage, "drop_id": day, "title": None,
        "error": (why or "the song gate held the drop; nothing was posted")[:600],
        "finished_at": iso(utcnow()), "run_url": run_url,
    })


def report_run_outcome(stages: list[tuple[str, str]], run_url: str, status_path: Path = STATUS_PATH) -> None:
    """Record real failures before cancellations; a skipped downstream job isn't a failure."""
    for conclusion, result, verb in (("failure", "failed", "failed"), ("cancelled", "cancelled", "was cancelled")):
        stage = next((name for name, outcome in stages if outcome == conclusion), None)
        if stage:
            catalog.update_status(status_path, last_run={
                "result": result, "stage": stage,
                "error": f"The {stage} stage {verb}. Open the run log for details.",
                "finished_at": iso(utcnow()), "run_url": run_url,
            })
            return


def is_release_day(profile: Profile, day: str) -> bool:
    """Every ``schedule.every_days`` days counted from ``schedule.anchor_date`` (both in the
    profile). The cron still fires daily; this is what turns the off-days into no-ops.
    Counting from a fixed date keeps the rhythm exact across month ends, which a
    day-of-month cron cannot."""
    every = int(profile.schedule.get("every_days", 1))
    if every <= 1:
        return True
    day = split_drop_id(day)[0]
    anchor = Date.fromisoformat(profile.schedule.get("anchor_date", day))
    return (Date.fromisoformat(day) - anchor).days % every == 0


def today_utc() -> str:
    return datetime.now(timezone.utc).date().isoformat()
