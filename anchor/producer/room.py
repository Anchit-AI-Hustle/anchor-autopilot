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

import json
from pathlib import Path

import numpy as np

from .. import songbook
from ..audio import decode, encode_mp3
from ..music import renderer_settings, write_wav
from ..util import log
from . import critic, mix, score, story, voice

ROUNDS = 4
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
        heard = listen(played["mix"], bpm)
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
        self.done: dict[tuple, tuple] = {}
        self.refused: dict[tuple, int] = {}

    def generate(self, brief: dict, out_dir: Path) -> tuple[Path, dict]:
        out_dir.mkdir(parents=True, exist_ok=True)
        song = songbook.find(brief.get("theme"))
        if song is None:
            # the book had no song left for this take: the take is lost, not the run (2026-12-23)
            raise NotGoodEnough([{"part": "story", "why": f"{brief.get('theme')!r} is not in the songbook"}])
        from ..util import seed_from
        k = (brief["id"], song.id, brief["bpm"], brief["key"])
        if k not in self.done:                                              # one band a song: every take is sung over the same one
            again = self.refused.get(k, 0)                                  # a refused band starts from a new page
            self.refused[k] = again + 1
            self.done[k] = band(song, bpm=float(brief["bpm"]), key=brief["key"], seed=seed_from("anchor-room", *map(str, k), again) % 2_000_000_000,
                                group=brief.get("genre_group") or "", lane=brief.get("lane") or "", shape=brief.get("shape") or "classic",
                                past=self.past, want_s=max(165.0, min(205.0, float(brief["duration_s"]))))
        s, played, rounds = self.done[k]
        under = voice.backing_for(s, played["backing"])
        write_wav(out_dir / "under.wav", under)
        encode_mp3(out_dir / "under.wav", out_dir / "under.mp3", 320)
        ask = voice.request(s, int(brief.get("attempt") or 0))
        req = ask["engine_request"] | self.sampler | ({"synth_model": self.model} if self.model else {})
        sung_brief = brief | {"lyrics": ask["lyrics"], "caption": ask["caption"], "engine_caption": ask["caption"],
                              "duration_s": ask["duration_s"], "src_audio": str(out_dir / "under.mp3"), "engine_request": req}
        take, stats = self.singer.generate(sung_brief, out_dir / "sing")
        lead, left = voice.alone(decode(take), under, out_dir / "sep")
        final = mix.play(s, voice=voice.place(s, lead))["mix"]
        heard = critic.listen(final, s.bpm)
        # the band's likeness to older songs was judged on the band; the voice cannot change its pattern
        notes = [n["why"] for n in critic.judge(heard)] + voice.silent_lines(s, lead)
        wav = out_dir / "song.wav"
        write_wav(wav, final)
        brief.update(lyrics=ask["lyrics"], duration_s=round(len(final) / SR, 1), arrangement="club",
                     room=s.fingerprint() | {"profile": rounds[-1]["heard"]["profile"]})
        (out_dir / "room.json").write_text(json.dumps({"sheet": s.as_dict(), "rounds": rounds, "band_left_in_voice": round(left, 3),
                                                       "song": heard, "notes": notes}, indent=1, default=_plain))
        return wav, stats | {"room": True, "critic": notes, "rounds": len(rounds), "band_left_in_voice": round(left, 3)}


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
