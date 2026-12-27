"""Indian classical instruments, played as parts and not laid on top.

Anchit, 2026-12-23: "ensure mixes with indian classical instruments on hard techno, acid and similar
beats and drops". A song in those genres is written in a raga: its scale, its strongest note and the
way it climbs and falls. The sitar plays the hook as a gat with slides, grace notes and fast runs, the
tabla speaks in the sixteenths the kick leaves free, a tihai (one phrase three times) lands on the
drop, and a bansuri or shehnai sings the breakdown over a harmonium drone.

Every note is a recording of a real instrument (``samples/LICENSES.md``, all CC0); only its pitch
curve, length and force are ours.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np

SR = 48000
HERE = Path(__file__).with_name("samples")

# scale in semitones; vadi = the degree the raga leans on; skip_up = degrees left out on the way up;
# turns = two-bar chords that keep the drone's root in them, so the harmony never leaves the raga
RAGAS = {
    "bhairavi": {"scale": (0, 1, 3, 5, 7, 8, 10), "minor": True, "vadi": 3, "skip_up": (), "turns": ((0, 0, 1, 0), (0, 5, 1, 0))},
    "kirwani": {"scale": (0, 2, 3, 5, 7, 8, 11), "minor": True, "vadi": 4, "skip_up": (), "turns": ((0, 0, 3, 4), (0, 5, 3, 4))},
    "jaunpuri": {"scale": (0, 2, 3, 5, 7, 8, 10), "minor": True, "vadi": 4, "skip_up": (2,), "turns": ((0, 5, 3, 0), (0, 0, 6, 5))},
    "bhimpalasi": {"scale": (0, 2, 3, 5, 7, 9, 10), "minor": True, "vadi": 3, "skip_up": (1, 5), "turns": ((0, 6, 3, 0), (0, 0, 6, 3))},
    "bhairav": {"scale": (0, 1, 4, 5, 7, 8, 11), "minor": False, "vadi": 5, "skip_up": (), "turns": ((0, 0, 1, 0), (0, 3, 1, 0))},
    "charukeshi": {"scale": (0, 2, 4, 5, 7, 8, 10), "minor": False, "vadi": 4, "skip_up": (), "turns": ((0, 0, 3, 6), (0, 3, 6, 0))},
}
WINDS = ("bansuri", "shehnai")

# a beat of tabla, one bol a sixteenth ("-" rests). The kick owns the first sixteenth, so only the
# ringing right hand may sound there; the left hand (ge) bends up in the gaps between kicks
BEATS = (("na", "-", "te", "te"), ("na", "-", "ge", "na"), ("-", "te", "ge", "-"), ("na", "ke", "te", "re"),
         ("-", "-", "tun", "te"), ("na", "te", "-", "ge"), ("tun", "-", "na", "te"), ("-", "ge", "na", "-"))
FILL = ("te", "re", "ke", "te")
# what the right drum's strokes ring at as recorded (measured; na and na_s sound on the third
# harmonic of a note they hardly play, as a rim stroke does)
RINGS = {"na": 279.4, "na_s": 284.5, "na_o": 311.6, "tun1": 314.5, "tun2": 315.4, "tun3": 315.6}
BOLS = {"na": ("na", "na_s", "na_o"), "te": ("te1", "te2", "te_ne", "te_m"), "re": ("re", "te_ne"), "ke": ("ke1", "ke2", "ke3"),
        "ge": ("ghe2", "ghe3", "ghe4", "ghe5"), "tun": ("tun1", "tun2", "tun3")}


@lru_cache(maxsize=None)
def _pitches() -> dict:
    return json.loads((HERE / "pitch.json").read_text())


@lru_cache(maxsize=None)
def sample(name: str) -> np.ndarray:
    """One recording, 48 kHz stereo (read only: it is shared)."""
    from ..audio import decode
    x = decode(HERE / f"{name}.flac")
    x.flags.writeable = False
    return x


def _read(src: np.ndarray, at: np.ndarray) -> np.ndarray:
    """``src`` at fractional positions, on a smooth curve through four samples."""
    i = np.maximum(1, at.astype(np.int64))
    f = (at - i)[:, None].astype(np.float32)
    a, b, d, e = src[i - 1], src[i], src[i + 1], src[i + 2]
    return (b + 0.5 * f * (d - a + f * (2 * a - 5 * b + 4 * d - e + f * (3 * (b - d) + e - a)))).astype(np.float32)


def belongs(group: str, bpm: float) -> bool:
    """Every techno and psy song, sung or rapped. Hip hop and slow rap keep their own band."""
    return group != "hiphop" and bpm >= 120


# ------------------------------------------------------------------ writing
def obey(degs: list[int], raga: str) -> list[int]:
    """The raga's way up: a degree it leaves out when climbing is stepped over."""
    skip, out = RAGAS[raga]["skip_up"], []
    for d in degs:
        out.append(d + 1 if out and d > out[-1] and d % 7 in skip else d)
    return out


def write(kind: str, minor: bool, r, past: list[dict] = ()) -> dict:
    """The raga, who plays, and what the tabla says."""
    names = [k for k, v in RAGAS.items() if v["minor"] == minor]
    last = (past[0].get("raga"), past[0].get("wind")) if past else (None, None)
    raga = r.choice([n for n in names if n != last[0]] or names)
    wind = r.choice([w for w in WINDS if w != last[1]] or list(WINDS))
    says = []
    while len(says) < 2:                                                       # a theka, and the one that takes over every other eight bars
        bars = [[r.choice(BEATS) for _ in range(4)] for _ in range(2)]
        bars[1][3] = FILL
        if not any("ge" in b for bar in bars for b in bar):
            bars[0][1] = ("na", "-", "ge", "na")
        line = [[i * 16 + b * 4 + k, bol] for i, bar in enumerate(bars) for b, beat in enumerate(bar) for k, bol in enumerate(beat) if bol != "-"]
        if line not in says:
            says.append(line)
    # the run that closes every eight bars: down the raga in sixteenths, turning back on itself, onto Sa
    d, taan = r.choice((9, 8, 7)), []
    while len(taan) < 11:
        taan.append(d)
        d += r.choices((-1, -2, 1), (6, 1, 2))[0]
        d = min(9, max(1, d))
    return {"raga": raga, "wind": wind, "tabla": says[0], "tabla_b": says[1], "taan": obey(taan, raga), "turn": r.choice(RAGAS[raga]["turns"])}


def tihai(gap: int) -> list[tuple[int, str]]:
    """One phrase three times inside ``gap`` sixteenths, its third "dha" falling on step ``gap``: the
    first beat of the drop."""
    period = 3 if gap < 11 else 4 if gap < 13 else 5                          # the longest that still fits whole
    lead = ("te", "ke") if period == 3 else ("te", "re", "ke")
    out = []
    for k in (2, 1, 0):
        at = gap - k * period
        out += [(at - len(lead) + i, b) for i, b in enumerate(lead)] + [(at, "dha")]
    return [x for x in out if x[0] >= 0]


# ------------------------------------------------------------------ playing
def _nearest(kind: str, hz: float) -> tuple[str, float]:
    return min(((n, p) for n, p in _pitches().items() if p and n.startswith(kind + "_")), key=lambda x: abs(np.log2(hz / x[1])))


def note(kind: str, hz: float, length: float, rs, *, start_hz: float | None = None, glide: float = 0.09, shake: float = 0.0,
         grace_hz: float | None = None, soft: bool = False) -> np.ndarray:
    """One note of a real instrument. ``start_hz``: slid into from that pitch (meend); ``grace_hz``: a
    touch of a neighbour first (kan); ``shake``: semitones of slow swing on a held note (gamak)."""
    name, own = _nearest(kind, hz)
    src = sample(name)
    ring = {"sitar": 0.10, "harmonium": 0.25}.get(kind, 0.07)
    n = int((length + ring) * SR)
    t = np.arange(n) / SR
    semi = np.zeros(n)
    if start_hz:
        semi += 12 * np.log2(start_hz / hz) * (1 - 1 / (1 + np.exp(-(t - 0.03 - glide / 2) / (glide / 8))))
    elif grace_hz:
        semi += 12 * np.log2(grace_hz / hz) / (1 + np.exp((t - 0.045) / 0.004))
    if shake:
        semi += shake * np.sin(2 * np.pi * rs.uniform(4.8, 5.6) * t) * np.clip((t - 0.18) / 0.25, 0, 1)
    at = np.cumsum(hz / own * 2 ** (semi / 12))
    at = at[at < len(src) - 4]
    x = _read(src, at)
    k = len(x)
    e = np.ones(k, np.float32)
    a = int((0.04 if soft else 0.001) * SR)
    e[:a] = np.linspace(0, 1, a)[:k]
    r = min(k, int(ring * SR))
    e[-r:] *= np.linspace(1, 0, r) ** 1.5                                   # the finger comes down as the next note is struck
    return x * e[:, None]


def stroke(bol: str, rs, sa_hz: float) -> np.ndarray:
    """One stroke; the right drum is tuned to the song's Sa. "dha" is both hands at once."""
    if bol == "dha":
        a, b = stroke("na", rs, sa_hz), stroke("ge", rs, sa_hz)
        out = np.zeros((max(len(a), len(b)), 2), np.float32)
        out[:len(a)] += a
        out[:len(b)] += b * 0.8
        return out * 0.8
    name = str(rs.choice(BOLS[bol]))
    src = sample("tabla_" + name)
    ratio = 1.0
    if name in RINGS:
        ratio = 2 ** ((((12 * np.log2(sa_hz / RINGS[name])) + 6) % 12 - 6) / 12)
        ratio = ratio if 0.75 < ratio < 1.34 else ratio * (0.7492 if ratio > 1 else 1.3348)      # a fifth away rather than out of shape
    ratio *= rs.uniform(0.995, 1.005)
    n = int(min(len(src) / ratio, (0.55 if bol == "ge" else 0.3) * SR)) - 4
    x = np.stack([np.interp(np.arange(n) * ratio, np.arange(len(src)), src[:, c]) for c in (0, 1)], 1)
    x[-n // 4:] *= np.linspace(1, 0, len(x[-n // 4:]))[:, None]
    return x.astype(np.float32)


# --------------------------------------------- for the engine that makes the whole song itself
CAPTION = ("sitar riff in raga {raga}, tabla between kicks", "bansuri breakdown, sitar and tabla drop",
           "sitar drop melody, tabla rolls", "tabla and sitar trade the drop")


def caption(r, minor: bool = True) -> str:
    """The same idea in the few words an audio model is given."""
    return r.choice(CAPTION).format(raga=r.choice([k for k, v in RAGAS.items() if v["minor"] == minor]).title())
