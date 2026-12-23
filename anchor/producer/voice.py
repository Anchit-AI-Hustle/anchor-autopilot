"""The singer: ACE-Step sings over the finished backing instead of inventing a whole song.

Only the bars that have words are sent (in order, joined together), so a take costs a third of a
full song, every line has a known place, and one voice carries the whole story. What comes back is
cut at the same bars and laid into the arrangement. The model's "lego" task is documented in
acestep.cpp docs/ARCHITECTURE.md (needs a base DiT). It hands back the voice alone in some takes and
the voice with the band in most, so ``alone`` checks and separates when it must.

She is not asked to sing over a drop or the outro: in all three finished rehearsals of 2026-12-22
nobody sang there. The drop gets what a producer gives it, a phrase sampled from her own build.
"""
from __future__ import annotations

from collections.abc import Callable
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from .. import lyriccheck
from . import synth as S
from .score import Score

SR = S.SR
Hear = Callable[[np.ndarray], str]                                               # what a clip of the voice says
TAGS = {"intro": "Intro - spoken", "verse": "Verse", "verse2": "Verse 2", "build": "Pre-Chorus",
        "break": "Bridge - soft", "build2": "Pre-Chorus"}
MOST_BARS = {"intro": 4}
CHOP_BARS = 2
HAS_LOW = 0.2                   # below this share a backing (a breakdown) has no low end to recognise the band by
VOICES = ("young woman, clear close voice, slight rasp", "young man, warm low voice, close to the microphone",
          "woman, low smoky voice, intimate", "man, raw tenor, voice breaking a little")


def sheet(s: Score, only: set[str] | None = None) -> list[dict]:
    """The sung stretches in order: which bars of the song, and where they sit in the short track.
    ``only`` keeps the named sections, for singing those again."""
    out, at = [], 0
    for sec in s.sections:
        if not sec.words or sec.name not in TAGS or only is not None and sec.name not in only:
            continue
        bars = min(sec.bars, MOST_BARS.get(sec.name, 16))
        first = sec.start + (sec.bars - bars if sec.name == "intro" else 0)
        out.append({"name": sec.name, "bar": first, "bars": bars, "at": at, "words": sec.words})
        at += bars
    return out


def backing_for(s: Score, backing: np.ndarray, only: set[str] | None = None) -> np.ndarray:
    """The band under the sung bars only, joined on the bar line."""
    n, f = lambda b: int(round(b * s.bar_s * SR)), int(0.006 * SR)                    # noqa: E731
    parts = []
    for p in sheet(s, only):
        x = backing[n(p["bar"]):n(p["bar"]) + n(p["bars"])].copy()
        x[:f] *= np.linspace(0, 1, f)[:, None]
        x[-f:] *= np.linspace(1, 0, f)[:, None]
        parts.append(x)
    return np.concatenate(parts) if parts else np.zeros((0, 2), np.float32)


def request(s: Score, only: set[str] | None = None) -> dict:
    """What the engine is asked for: words, one singer, and the task. Nothing about drums or drops."""
    who = VOICES[s.seed % len(VOICES)]                                   # one singer a song, also when a part is sung again
    style = {"rap": "rhythmic half-spoken rap verses, sung hook"}.get(s.kind, "sung close and quiet in the verse, open and pleading in the hook")
    p = sheet(s, only)
    return {"caption": f"solo lead vocal, {who}, {style}, honest, human, breaths left in, dry recording, English, {s.bpm:g} BPM, {s.key}",
            "lyrics": "\n\n".join("\n".join([f"[{TAGS[x['name']]}]", *x["words"]]) for x in p) + "\n",
            "duration_s": round(sum(x["bars"] for x in p) * s.bar_s, 2),
            "engine_request": {"task_type": "lego", "track": "vocals"}}


def chop(s: Score, voice: np.ndarray, hear: Hear | None = None) -> np.ndarray | None:
    """The hook as a sample: the two bars of a build where the title is clearest, then loudest, or
    None if there is no such place. Every drop repeats it, so a mumbled one would be the song's
    most heard line. ``hear`` tells what a clip says; without it the loudest is the best guess."""
    n = lambda b: int(round(b * s.bar_s * SR))                                     # noqa: E731
    title = lyriccheck._words(s.title)
    best, most = None, (0.0, 1e-3)
    for p in sheet(s):
        if p["name"] not in ("build", "build2"):
            continue
        for k in range(p["bars"] - CHOP_BARS + 1):
            x = voice[n(p["at"] + k):n(p["at"] + k) + n(CHOP_BARS)]
            loud = min((float(np.sqrt(np.mean(h ** 2))) for h in np.array_split(x, CHOP_BARS) if len(h)), default=0.0)   # both bars sung
            if loud <= 1e-3:
                continue
            clear = _share(title, hear(x)) if hear else 1.0
            if clear >= 0.5 and (clear, loud) > most:
                best, most = x, (clear, loud)
    return best


def _share(want: list[str], said: str) -> float:
    """How much of ``want`` is in ``said``, in order (0 to 1)."""
    got = lyriccheck._words(said)
    return sum(m.size for m in SequenceMatcher(None, want, got, autojunk=False).get_matching_blocks()) / max(1, len(want))


def place(s: Score, voice: np.ndarray, hear: Hear | None = None) -> np.ndarray:
    """The take cut at its bars and laid back into the song; her hook, sampled, calls in every drop
    and comes back once, quietly, in the outro."""
    n = lambda b: int(round(b * s.bar_s * SR))                                     # noqa: E731
    out = np.zeros((int((s.duration_s + 3) * SR), 2), np.float32)

    def lay(x: np.ndarray, at: int, gain: float = 1.0) -> None:
        x, f = x[: max(0, len(out) - at)].copy(), min(len(x) // 2, int(0.02 * SR))
        if f:
            x[:f] *= np.linspace(0, 1, f)[:, None]
            x[-f:] *= np.linspace(1, 0, f)[:, None]
            out[at:at + len(x)] += x * gain

    for p in sheet(s):
        lay(voice[n(p["at"]):n(p["at"]) + n(p["bars"])], n(p["bar"]))
    phrase = chop(s, voice, hear)
    if phrase is not None:
        for sec in s.sections:
            if sec.name in ("drop", "drop2", "final"):
                for k in range(0, sec.bars - CHOP_BARS + 1, 8):
                    lay(phrase, n(sec.start + k), 0.9 if k % 16 == 0 else 0.6)
            elif sec.name == "outro":
                lay(phrase, n(sec.start), 0.45)
    return out


def band_left(voice: np.ndarray, backing: np.ndarray) -> float:
    """How much of the band is still in a take (0 none, 1 all): the share of the backing's own
    low end, where no voice lives, that came back with it."""
    n = min(len(voice), len(backing))
    lo = lambda x: float(np.sqrt(np.mean(S.band(x[:n], 35, 90) ** 2)))             # noqa: E731
    full = lambda x: float(np.sqrt(np.mean(x[:n] ** 2))) + 1e-9                    # noqa: E731
    return min(1.0, (lo(voice) / full(voice)) / max(HAS_LOW, lo(backing) / full(backing)))


def alone(voice: np.ndarray, backing: np.ndarray, work: Path) -> tuple[np.ndarray, float]:
    """(the voice by itself, how much band came with it). Separates with demucs only when needed."""
    left = band_left(voice, backing)
    tell = np.sqrt(np.mean(S.band(backing, 35, 90) ** 2)) > HAS_LOW * np.sqrt(np.mean(backing ** 2))
    if left < 0.12 and tell:
        return voice, left
    from ..audio import decode
    from ..lyrics import vocal_stem
    from ..music import write_wav
    work.mkdir(parents=True, exist_ok=True)
    write_wav(work / "take.wav", voice)
    stem = vocal_stem(work / "take.wav", work)
    if stem is None and left < 0.12:
        return voice, left
    if stem is None:
        raise RuntimeError("the take has the band in it and the voice could not be separated")
    return decode(stem), left


def made_out(s: Score, voice: np.ndarray, hear: Hear | None) -> dict[str, float]:
    """How much of each section's words can be made out (0 to 1). ``hear`` tells what a clip says, or
    is None when there is no recogniser: then a section that is sung counts whole.

    Each section is played to it alone. Cutting one transcript of the whole take by its word times
    gave a verse 0 that the same recogniser read back word for word (envy, 2026-12-23)."""
    n = lambda b: int(round(b * s.bar_s * SR))                                     # noqa: E731
    silent = {x.rsplit(" ", 1)[-1] for x in silent_lines(s, voice)}
    out = {}
    for p in sheet(s):
        if p["name"] in silent or "sings" in silent:
            out[p["name"]] = 0.0
            continue
        if hear is None:
            out[p["name"]] = 1.0
            continue
        said = hear(voice[n(p["at"]):n(p["at"]) + n(p["bars"])])
        want = lyriccheck._words(" ".join(p["words"]))
        # a title sung as another word costs the song its release, so it costs the section half
        named = " ".join(w for w in lyriccheck._words(s.title) if w in want)
        wrong = lyriccheck.misheard_title(said, named, sheet="\n".join(p["words"]), min_exact=0.4)      # the release check's own measure
        out[p["name"]] = round(_share(want, said) * (0.5 if wrong else 1.0), 2)
    return out


def patch(s: Score, voice: np.ndarray, again: np.ndarray, sung: set[str] | None, take: set[str]) -> np.ndarray:
    """``voice`` with the sections in ``take`` cut in from ``again``, a take of only the ``sung`` ones (None: of all)."""
    n = lambda b: int(round(b * s.bar_s * SR))                                     # noqa: E731
    out, where = voice.copy(), {p["name"]: p["at"] for p in sheet(s)}
    size = lambda x: float(np.percentile(np.abs(x), 99)) if len(x) else 0.0         # noqa: E731
    gain = float(np.clip(size(voice) / max(size(again), 1e-4), 0.5, 2.0)) if size(voice) > 0.01 else 1.0
    f = int(0.02 * SR)
    for p in sheet(s, sung):
        if p["name"] in take:
            x = again[n(p["at"]):n(p["at"]) + n(p["bars"])] * gain
            to = n(where[p["name"]])
            x = x[: max(0, len(out) - to)]
            out[to:to + n(p["bars"])] = 0
            if len(x) > 2 * f:
                x[:f] *= np.linspace(0, 1, f)[:, None]
                x[-f:] *= np.linspace(1, 0, f)[:, None]
            out[to:to + len(x)] = x
    return out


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
