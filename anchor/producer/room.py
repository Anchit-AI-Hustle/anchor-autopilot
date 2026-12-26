"""The room: five jobs round one sheet, and a critic by the door.

  story    picks the words that carry one scene, one turn and one hook, and the sounds of its things
  score    writes the groove, the hook and the bar map, away from recent songs' patterns
  mix      plays and mixes them
  critic   hears only the audio and names the part that is weak
  voice    the AI singer, over the finished band

The critic's note goes to the part it names: only that part is drawn again, the rest is kept.
A band the critic still refuses after ``ROUNDS`` is not sung over at all.
"""
from __future__ import annotations

import importlib.util
import json
import tempfile
from pathlib import Path

import numpy as np

from .. import lyriccheck, songbook, songgate
from ..audio import decode, encode_mp3
from ..cloud_gpu import NoGpuLeft
from ..music import renderer_settings, write_wav
from ..util import log
from . import critic, mix, score, story, voice

ROUNDS = 4
PASSES = 3                  # calls of the singer: one for the whole song, then up to two for only the parts she missed
CLEAR = 0.5                 # the share of a section's words that must be made out for it to be kept
SR = mix.SR


class NotGoodEnough(RuntimeError):
    """The critic still refuses; ``notes`` says why."""
    def __init__(self, notes: list[dict]):
        super().__init__("the critic refused the band: " + "; ".join(n["why"] for n in notes))
        self.notes = notes


def past_songs(history: list[dict], n: int = 40) -> list[dict]:
    return [d["room"] for d in history[:n] if (d.get("room") or {}).get("bass")]


def weigh(mix_: np.ndarray) -> dict:
    """The song gate's own measures of a band nobody has sung over yet."""
    with tempfile.TemporaryDirectory() as d:
        write_wav(Path(d) / "band.wav", mix_)
        return songgate.measure(str(Path(d) / "band.wav"))


def balance(sound: dict, m: dict, hard: bool) -> float | None:
    """How far everything over the kick and sub has to come down (dB, sound["over_db"]), or None when
    the band weighs right. Two of six rehearsals on 2026-12-23 failed the song gate for a balance
    their bands already had before an hour of singing: low end 0.45 of 0.62, melody a hair under.
    The voice takes up to 0.05 of the low end's share, so a band needs room to spare."""
    low, want = float(m.get("low_end_share") or 1), songgate.CHECKS["low_end_share"][1] + 0.07
    now = float(sound.get("over_db", 0))
    down = 0.0
    if hard and low < want:
        down = 10 * np.log10(want / (1 - want) * (1 - low) / low) + 0.5
    if float(m.get("melody_share") or 1) < songgate.CHECKS["melody_share"][1] + 0.01:
        down = max(down, 2.0)                                                   # a kick's click is what drowns the tune
    new = round(float(min(7.0, now + down)), 1)
    return new if new > now else None


def refused(m: dict, hard: bool) -> list[dict]:
    """What the song gate would refuse whatever she sings: how the kick and bass hold together, how often
    the song turns, and any squared-off peaks. The band is written again now, not after an hour of singing."""
    part = {"low_end_crest": "groove", "section_changes": "sections", "squared_peaks_pct": "sound", "punch_db": "sound"}
    return [{"part": part[f["check"]], "check": f["check"], "value": f["value"], "limit": f["limit"], "why": f["why"]}
            for f in songgate.judge(m, hard) if f["check"] in part]


def band(song, *, bpm: float, key: str, seed: int, group: str, lane: str = "", shape: str = "classic", past: list[dict] = (),
         want_s: float = 185.0, play=mix.play, listen=critic.listen, scales=None) -> tuple[score.Score, dict, list[dict]]:
    """(sheet, the played band, what each round of listening said)."""
    words = story.words_for(song)
    wrong = story.problems(words, song.title)
    if wrong:
        log(f"room: the words of {song.title!r}: {'; '.join(wrong)}")
    redo: dict[str, int] = {}
    faders: dict[str, float] = {}
    rounds, kept = [], None
    for turn in range(ROUNDS):
        s = score.write(song.title, bpm=bpm, key=key, seed=seed, group=group, lane=lane, shape=shape, words=words,
                        foley=story.foley_for(song), past=list(past), want_s=want_s, redo=redo, story=song.about)
        s.sound.update(faders)
        played, gate = play(s), {}
        for again in range(3 if scales else 0):
            gate = scales(played["mix"])
            over = balance(s.sound, gate, group == "hardtech")
            thin = group == "hardtech" and "hold" not in s.sound and float(gate.get("low_end_crest") or 0) > songgate.CHECKS["low_end_crest"][1] - 0.04
            if again == 2 or (over is None and not thin):
                break
            if over is not None:
                log(f"room: the low end is too light, so the rest comes down {over} dB")
                faders["over_db"] = s.sound["over_db"] = over
            if thin:
                log("room: nothing between the kicks, so the bass and rumble are held up behind them")
                faders["hold"] = s.sound["hold"] = 0.8
            played = play(s)
        heard = listen(played["mix"], bpm, ours=True)
        heard["alike"] = critic.alike(heard["profile"], [p["profile"] for p in past if p.get("profile")])
        notes = critic.judge(heard) + refused(gate, group == "hardtech")
        rounds.append({"round": turn + 1, "heard": heard, "notes": notes, "redone": dict(redo)})
        log(f"room: round {turn + 1}: " + ("the critic lets it through" if not notes else "; ".join(f"{n['part']} back: {n['why']}" for n in notes)))
        kept = (s, played)
        if not notes:
            return *kept, rounds
        for part in {n["part"] for n in notes}:
            redo[part] = redo.get(part, 0) + 1
    raise NotGoodEnough(rounds[-1]["notes"])


class RoomEngine:
    """Stands where the music engine stood: same call, but the song is ours and the engine sings."""
    name = "room"

    def __init__(self, singer, history: list[dict] = (), model: str | None = None, sampler: dict | None = None,
                 sing_batch: int = 1, passes: int = PASSES):
        self.singer, self.past = singer, past_songs(list(history))
        self.model, self.sampler = model, sampler or {}
        # a GPU sings several passes in one call for little more than one; a CPU pays for each in full
        self.sing_batch, self.passes = max(1, int(sing_batch)), max(1, int(passes))

    def _take(self, s, backing, brief: dict, out_dir: Path, only: set[str] | None, n: int) -> tuple[list[tuple[np.ndarray, float]], dict]:
        """One call of the singer over the whole sheet or only some of it: ([(voice alone, band left)
        for every pass it sang], stats)."""
        out_dir.mkdir(parents=True, exist_ok=True)
        under = voice.backing_for(s, backing, only)
        write_wav(out_dir / "under.wav", under)
        encode_mp3(out_dir / "under.wav", out_dir / "under.mp3", 320)
        ask = voice.request(s, only)
        req = ask["engine_request"] | self.sampler | ({"synth_model": self.model} if self.model else {})
        if self.sing_batch > 1:
            req["synth_batch_size"] = self.sing_batch
        take, stats = self.singer.generate(
            brief | {"lyrics": ask["lyrics"], "caption": ask["caption"], "engine_caption": ask["caption"], "duration_s": ask["duration_s"],
                     "seed": int(brief.get("seed") or 0) + 7919 * n, "src_audio": str(out_dir / "under.mp3"), "engine_request": req}, out_dir / "sing")
        sung, lost = [], None
        for i, x in enumerate(np.array_split(decode(take), int(stats.get("batch") or 1))):      # equal lengths, joined end to end
            try:
                lead, left = voice.alone(x, under, out_dir / f"sep-{i}")
            except RuntimeError as exc:
                lost = exc
                continue
            full = np.zeros_like(under)                                      # the engine may hand back a little more or less
            full[: len(lead)] = lead[: len(full)]
            sung.append((full, left))
        if not sung:
            raise lost or RuntimeError("the singer handed back nothing")
        return sung, stats

    def sing(self, s, backing, brief: dict, out_dir: Path) -> tuple[np.ndarray, float, dict, dict]:
        """A lead put together the way a studio does it: the clearest whole pass, its weak sections
        taken from the other passes, and what is still weak sung again."""
        hear = self.hearing(out_dir)
        try:
            sung, stats = self._take(s, backing, brief, out_dir, None, 0)
        except RuntimeError as exc:
            if isinstance(exc, NoGpuLeft):
                raise
            raise NotGoodEnough([{"part": "voice", "why": str(exc)}]) from exc       # one lost take, never a lost run
        heard = [(voice.made_out(s, x, hear), x, left) for x, left in sung]
        # one pass carries the song, so she keeps one voice; the others only fill what it lost
        heard.sort(key=lambda h: -sum(min(v, 0.8) for v in h[0].values()))
        got, lead, left = heard[0]
        lost = {k for k, v in got.items() if v < CLEAR}
        for other, x, _ in heard[1:]:
            better = {k for k in lost if other[k] > got[k]}
            lead = voice.patch(s, lead, x, None, better)
            got = got | {k: other[k] for k in better}
        for n in range(1, self.passes + 1):
            weak = {k for k, v in got.items() if v < CLEAR}
            again = bool(weak) and n < self.passes
            log(f"room: words made out by section {got}" + (f"; singing again: {', '.join(sorted(weak))}" if again else ""))
            if not again:
                break
            try:
                more, st = self._take(s, backing, brief, out_dir / f"again-{n}", weak, n)
            except RuntimeError as exc:                                      # what was sung so far still stands
                log(f"room: pass {n + 1} lost ({str(exc)[:120]})")
                break
            stats["total_s"] = round(float(stats.get("total_s") or 0) + float(st.get("total_s") or 0), 1)
            for x, _ in more:
                new = voice.made_out(s, voice.patch(s, lead, x, weak, weak), hear)
                better = {k for k in weak if new[k] > got[k]}
                lead = voice.patch(s, lead, x, weak, better)
                got = got | {k: new[k] for k in better}
        return lead, left, stats, got

    @staticmethod
    def can_hear() -> bool:
        return lyriccheck.enabled() and importlib.util.find_spec("faster_whisper") is not None

    def hearing(self, work: Path) -> voice.Hear | None:
        """What a clip of her voice says, by the recogniser that judges the finished song."""
        if not self.can_hear():
            return None

        def hear(x: np.ndarray) -> str:
            write_wav(work / "clip.wav", x)
            return lyriccheck.hear(work / "clip.wav") or ""
        return hear

    def generate(self, brief: dict, out_dir: Path) -> tuple[Path, dict]:
        out_dir.mkdir(parents=True, exist_ok=True)
        song = songbook.find(brief.get("theme"))
        if song is None:
            # the book had no song left for this take: the take is lost, not the run (2026-12-23)
            raise NotGoodEnough([{"part": "story", "why": f"{brief.get('theme')!r} is not in the songbook"}])
        from ..util import seed_from
        # a band of its own for every take: writing one costs under a minute, singing one most of an
        # hour, so a band the song gate would refuse must never be sung over twice
        k = (brief["id"], song.id, brief["bpm"], brief["key"], int(brief.get("attempt") or 0))
        s, played, rounds = band(song, bpm=float(brief["bpm"]), key=brief["key"], seed=seed_from("anchor-room", *map(str, k)) % 2_000_000_000,
                                 group=brief.get("genre_group") or "", lane=brief.get("lane") or "", shape=brief.get("shape") or "classic",
                                 past=self.past, want_s=max(165.0, min(205.0, float(brief["duration_s"]))), scales=weigh)
        ask = voice.request(s)
        lead, left, stats, clear = self.sing(s, played["backing"], brief, out_dir)
        write_wav(out_dir / "lead.wav", lead)
        final = mix.play(s, voice=voice.place(s, lead, self.hearing(out_dir)))["mix"]
        heard = critic.listen(final, s.bpm, ours=True)
        # the band's likeness to older songs was judged on the band; the voice cannot change its pattern
        notes = [n["why"] for n in critic.judge(heard)] + voice.silent_lines(s, lead)
        wav = out_dir / "song.wav"
        write_wav(wav, final)
        # what is written about the song is what is in it, not the old engine's prompt
        brief.update(lyrics=ask["lyrics"], duration_s=round(len(final) / SR, 1), arrangement="club", shape=s.shape,
                     textures=[story.SOUND_OF[f] for f in s.foley], special=story.moment(s.foley),
                     sound={"lead": s.sound["lead"], "bass": s.sound["bass"], "drums": s.sound["perc"]},
                     room=s.fingerprint() | {"profile": rounds[-1]["heard"]["profile"]})
        (out_dir / "room.json").write_text(json.dumps({"sheet": s.as_dict(), "rounds": rounds, "band_left_in_voice": round(left, 3),
                                                       "song": heard, "notes": notes, "words_by_section": clear}, indent=1, default=_plain))
        return wav, stats | {"room": True, "critic": notes, "rounds": len(rounds), "band_left_in_voice": round(left, 3), "words_by_section": clear}


def _plain(x):
    return x.item() if isinstance(x, np.generic) else str(x)


def seat(engine, profile_music: dict, history: list[dict]):
    """The room round ``engine`` when it can sing over a backing and the profile asks for it; the
    engine itself otherwise, so a renderer that cannot take a backing works as it did."""
    cfg = profile_music.get("producer") or {}
    if not cfg.get("enabled") or not getattr(engine, "sings_over", False):
        return engine
    here = renderer_settings(profile_music)                                                # a renderer may hold another model
    return RoomEngine(engine, history, here.get("sing_model") or cfg.get("sing_model"), dict(cfg.get("sampler") or {}),
                      sing_batch=here.get("sing_batch") or 1, passes=here.get("sing_passes") or PASSES)
