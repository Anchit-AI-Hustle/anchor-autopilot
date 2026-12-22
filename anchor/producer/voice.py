"""The singer: ACE-Step sings over the finished backing instead of inventing a whole song.

Only the bars that have words are sent (in order, joined together), so a take costs a third of a
full song, every line has a known place, and one voice carries the whole story. What comes back is
cut at the same bars and laid into the arrangement. The model's "lego" task is documented in
acestep.cpp docs/ARCHITECTURE.md (needs a base DiT); whether it hands back the voice alone or the
voice with the band is not documented, so ``alone`` checks and separates when it must.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import synth as S
from .score import Score

SR = S.SR
TAGS = {"intro": "Intro - spoken", "verse": "Verse", "verse2": "Verse 2", "build": "Pre-Chorus", "drop": "Chorus - shouted",
        "break": "Bridge - soft", "build2": "Pre-Chorus", "outro": "Outro - spoken"}
MOST_BARS = {"intro": 4, "drop": 4, "outro": 4}
VOICES = ("young woman, clear close voice, slight rasp", "young man, warm low voice, close to the microphone",
          "woman, low smoky voice, intimate", "man, raw tenor, voice breaking a little")


def sheet(s: Score) -> list[dict]:
    """The sung stretches in order: which bars of the song, and where they sit in the short track."""
    out, at = [], 0
    for sec in s.sections:
        if not sec.words or sec.name in ("drop2", "final"):                 # later drops reuse the first one's shout
            continue
        bars = min(sec.bars, MOST_BARS.get(sec.name, 16))
        first = sec.start + (sec.bars - bars if sec.name == "intro" else 0)
        out.append({"name": sec.name, "bar": first, "bars": bars, "at": at, "words": sec.words})
        at += bars
    return out


def backing_for(s: Score, backing: np.ndarray) -> np.ndarray:
    """The band under the sung bars only, joined on the bar line."""
    n, f = lambda b: int(round(b * s.bar_s * SR)), int(0.006 * SR)                    # noqa: E731
    parts = []
    for p in sheet(s):
        x = backing[n(p["bar"]):n(p["bar"]) + n(p["bars"])].copy()
        x[:f] *= np.linspace(0, 1, f)[:, None]
        x[-f:] *= np.linspace(1, 0, f)[:, None]
        parts.append(x)
    return np.concatenate(parts) if parts else np.zeros((0, 2), np.float32)


def request(s: Score, seed: int = 0) -> dict:
    """What the engine is asked for: words, one singer, and the task. Nothing about drums or drops."""
    who = VOICES[(s.seed + seed) % len(VOICES)]
    style = {"rap": "rhythmic half-spoken rap verses, sung hook"}.get(s.kind, "sung close and quiet in the verse, open and pleading in the hook")
    p = sheet(s)
    return {"caption": f"solo lead vocal, {who}, {style}, honest, human, breaths left in, dry recording, English, {s.bpm:g} BPM, {s.key}",
            "lyrics": "\n\n".join("\n".join([f"[{TAGS[x['name']]}]", *x["words"]]) for x in p) + "\n",
            "duration_s": round(sum(x["bars"] for x in p) * s.bar_s, 2),
            "engine_request": {"task_type": "lego", "track": "vocals"}}


def place(s: Score, voice: np.ndarray) -> np.ndarray:
    """The take cut at its bars and laid back into the song, the shout answered in every later drop."""
    n = lambda b: int(round(b * s.bar_s * SR))                                     # noqa: E731
    out = np.zeros((int((s.duration_s + 3) * SR), 2), np.float32)

    def lay(x: np.ndarray, at: int, gain: float = 1.0) -> None:
        x, f = x[: max(0, len(out) - at)].copy(), min(len(x) // 2, int(0.02 * SR))
        if f:
            x[:f] *= np.linspace(0, 1, f)[:, None]
            x[-f:] *= np.linspace(1, 0, f)[:, None]
            out[at:at + len(x)] += x * gain

    shout = None
    for p in sheet(s):
        x = voice[n(p["at"]):n(p["at"]) + n(p["bars"])]
        lay(x, n(p["bar"]))
        if p["name"] == "drop":
            shout = x
    if shout is not None:
        for sec in s.sections:
            if sec.name in ("drop", "drop2", "final"):
                for k in range(0 if sec.name != "drop" else 16, sec.bars - 3, 16):
                    lay(shout, n(sec.start + k), 0.9)
    return out


def band_left(voice: np.ndarray, backing: np.ndarray) -> float:
    """How much of the band is still in a take (0 none, 1 all): the share of the backing's own
    low end, where no voice lives, that came back with it."""
    n = min(len(voice), len(backing))
    lo = lambda x: float(np.sqrt(np.mean(S.band(x[:n], 35, 90) ** 2)))             # noqa: E731
    full = lambda x: float(np.sqrt(np.mean(x[:n] ** 2))) + 1e-9                    # noqa: E731
    return min(1.0, (lo(voice) / full(voice)) / max(1e-6, lo(backing) / full(backing)))


def alone(voice: np.ndarray, backing: np.ndarray, work: Path) -> tuple[np.ndarray, float]:
    """(the voice by itself, how much band came with it). Separates with demucs only when needed."""
    left = band_left(voice, backing)
    if left < 0.12:
        return voice, left
    from ..audio import decode
    from ..lyrics import vocal_stem
    from ..music import write_wav
    work.mkdir(parents=True, exist_ok=True)
    write_wav(work / "take.wav", voice)
    stem = vocal_stem(work / "take.wav", work)
    if stem is None:
        raise RuntimeError("the take has the band in it and the voice could not be separated")
    return decode(stem), left


def silent_lines(s: Score, voice: np.ndarray) -> list[str]:
    """The sung stretches where nobody sings. A story with its turn missing is not a story."""
    n = lambda b: int(round(b * s.bar_s * SR))                                     # noqa: E731
    a = np.abs(voice).max(1) if voice.ndim == 2 else np.abs(voice)
    if not len(a) or a.max() < 1e-3:
        return ["nobody sings"]
    floor, hop, out = np.percentile(a, 99) * 0.08, SR // 20, []
    for p in sheet(s):
        x = a[n(p["at"]):n(p["at"]) + n(p["bars"])]
        x = x[: len(x) // hop * hop].reshape(-1, hop).max(1) if len(x) >= hop else np.zeros(1)
        if (x > floor).mean() < 0.12:
            out.append(f"nobody sings in the {p['name']}")
    return out
