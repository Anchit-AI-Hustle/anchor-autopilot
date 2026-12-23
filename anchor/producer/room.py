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
from pathlib import Path

import numpy as np

from .. import lyriccheck, songbook
from ..audio import decode, encode_mp3
from ..cloud_gpu import NoGpuLeft
from ..lyrics import heard_words
from ..music import renderer_settings, write_wav
from ..util import log
from . import critic, mix, score, story, voice

ROUNDS = 4
PASSES = 3                  # one whole take, then up to two of only the parts she missed
CLEAR = 0.5                 # the share of a section's words that must be made out for it to be kept
SR = mix.SR


class NotGoodEnough(RuntimeError):
    """The critic still refuses; ``notes`` says why."""
    def __init__(self, notes: list[dict]):
        super().__init__("the critic refused the band: " + "; ".join(n["why"] for n in notes))
        self.notes = notes


def past_songs(history: list[dict], n: int = 40) -> list[dict]:
    return [d["room"] for d in history[:n] if (d.get("room") or {}).get("bass")]


def band(song, *, bpm: float, key: str, seed: int, group: str, lane: str = "", shape: str = "classic", past: list[dict] = (),
         want_s: float = 185.0, play=mix.play, listen=critic.listen) -> tuple[score.Score, dict, list[dict]]:
    """(sheet, the played band, what each round of listening said)."""
    words = story.words_for(song)
    wrong = story.problems(words, song.title)
    if wrong:
        log(f"room: the words of {song.title!r}: {'; '.join(wrong)}")
    redo: dict[str, int] = {}
    rounds, kept = [], None
    for turn in range(ROUNDS):
        s = score.write(song.title, bpm=bpm, key=key, seed=seed, group=group, lane=lane, shape=shape, words=words,
                        foley=story.foley_for(song), past=list(past), want_s=want_s, redo=redo, story=song.about)
        played = play(s)
        heard = listen(played["mix"], bpm, ours=True)
        heard["alike"] = critic.alike(heard["profile"], [p["profile"] for p in past if p.get("profile")])
        notes = critic.judge(heard)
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

    def __init__(self, singer, history: list[dict] = (), model: str | None = None, sampler: dict | None = None):
        self.singer, self.past = singer, past_songs(list(history))
        self.model, self.sampler = model, sampler or {}

    def _take(self, s, backing, brief: dict, out_dir: Path, only: set[str] | None, n: int) -> tuple[np.ndarray, float, dict]:
        """One pass of the singer over the whole sheet or only some of it: (voice alone, band left, stats)."""
        out_dir.mkdir(parents=True, exist_ok=True)
        under = voice.backing_for(s, backing, only)
        write_wav(out_dir / "under.wav", under)
        encode_mp3(out_dir / "under.wav", out_dir / "under.mp3", 320)
        ask = voice.request(s, only)
        req = ask["engine_request"] | self.sampler | ({"synth_model": self.model} if self.model else {})
        take, stats = self.singer.generate(
            brief | {"lyrics": ask["lyrics"], "caption": ask["caption"], "engine_caption": ask["caption"], "duration_s": ask["duration_s"],
                     "seed": int(brief.get("seed") or 0) + 7919 * n, "src_audio": str(out_dir / "under.mp3"), "engine_request": req}, out_dir / "sing")
        lead, left = voice.alone(decode(take), under, out_dir / "sep")
        full = np.zeros_like(under)                                          # the engine may hand back a little more or less
        full[: len(lead)] = lead[: len(full)]
        return full, left, stats

    def sing(self, s, backing, brief: dict, out_dir: Path) -> tuple[np.ndarray, float, dict, dict]:
        """A lead put together the way a studio does it: one whole take, then only the sections whose
        words cannot be made out are sung again, and each section keeps its clearest pass."""
        def clear(x: np.ndarray, name: str) -> dict[str, float]:
            if not self.can_hear():
                return voice.made_out(s, x, None)
            write_wav(out_dir / name, x)
            return voice.made_out(s, x, heard_words(out_dir / name))

        try:
            lead, left, stats = self._take(s, backing, brief, out_dir, None, 0)
        except RuntimeError as exc:
            if isinstance(exc, NoGpuLeft):
                raise
            raise NotGoodEnough([{"part": "voice", "why": str(exc)}]) from exc       # one lost take, never a lost run
        got = clear(lead, "lead-0.wav")
        for n in range(1, PASSES):
            weak = {k for k, v in got.items() if v < CLEAR}
            log(f"room: words made out by section {got}" + (f"; singing again: {', '.join(sorted(weak))}" if weak else ""))
            if not weak:
                break
            try:
                more, _, st = self._take(s, backing, brief, out_dir / f"again-{n}", weak, n)
            except RuntimeError as exc:                                      # what was sung so far still stands
                log(f"room: pass {n + 1} lost ({str(exc)[:120]})")
                break
            stats["total_s"] = round(float(stats.get("total_s") or 0) + float(st.get("total_s") or 0), 1)
            tried = voice.patch(s, lead, more, weak, weak)
            new = clear(tried, f"lead-{n}.wav")
            better = {k for k in weak if new[k] > got[k]}
            lead = voice.patch(s, lead, more, weak, better)
            got |= {k: new[k] for k in better}
        return lead, left, stats, got

    @staticmethod
    def can_hear() -> bool:
        return lyriccheck.enabled() and importlib.util.find_spec("faster_whisper") is not None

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
                                 past=self.past, want_s=max(165.0, min(205.0, float(brief["duration_s"]))))
        ask = voice.request(s)
        lead, left, stats, clear = self.sing(s, played["backing"], brief, out_dir)
        final = mix.play(s, voice=voice.place(s, lead))["mix"]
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
    model = renderer_settings(profile_music).get("sing_model") or cfg.get("sing_model")   # a renderer may hold another one
    return RoomEngine(engine, history, model, dict(cfg.get("sampler") or {}))
