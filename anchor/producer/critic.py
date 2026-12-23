"""The critic: hears only the finished audio and the tempo, never the sheet, and names the part to
send back.

It did not write any of the song, so it cannot mark its own homework. Its limits come from
measuring 12 songs Anchit made and chose himself and 22 the old engine made (2026-12-22, see
artist/producer_rules.md). It can say a song is stiff, repeats itself or drops into nothing. It
cannot say a song moves anybody: that stays with a listener.
"""
from __future__ import annotations

import numpy as np
from scipy.signal import butter, resample_poly, sosfiltfilt

SR = 24000
FPS = 200
# measure -> (lowest, highest, the part of the room it belongs to, what a listener would say)
LIMITS = {
    "pulse_db": (1.0, 21.0, "groove", "the low end does not bounce between the kicks"),
    "repeat": (None, 0.95, "groove", "the drop plays the same eight bars again and again"),
    "drops": (1, None, "sections", "no drop: nothing arrives"),
    "drop_jump_db": (3.5, None, "sections", "the drop is hardly louder than what leads to it"),
    "low_return_db": (8.0, None, "sections", "the bass never leaves, so its return is not felt"),
    "quiet_share": (0.12, 0.76, "sections", "no room to breathe between the loud parts, or too much of it"),
    "alike": (None, 0.93, "groove", "its groove is the groove of another ANCHOR song"),
}


def _env(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    y = sosfiltfilt(butter(4, [lo, hi], "band", fs=SR, output="sos"), x) ** 2
    h = SR // FPS
    n = len(y) // h
    return y[: n * h].reshape(n, h).mean(1)


def _db(v):
    return 10 * np.log10(np.asarray(v) + 1e-9)


def listen(audio: np.ndarray, bpm: float, sr: int = 48000, ours: bool = False) -> dict:
    """What can be heard on the bar grid: bounce, repetition, drops, breath and ending. ``ours`` is a
    song this room just played: its tempo is exact and bar one is the first sample. Searching for
    either there found a wrong grid in 3 of 12 songs (kick and off-beat hat cancel out) and sent
    good bands back."""
    x = audio.mean(1) if audio.ndim == 2 else audio
    x = resample_poly(x.astype(np.float64), SR // np.gcd(SR, sr), sr // np.gcd(SR, sr))
    low, mid, high = _env(x, 30, 150), _env(x, 200, 2000), _env(x, 3000, 10000)
    t = np.arange(len(low)) / FPS
    flux = np.maximum(0, np.diff(np.log(low + 1e-7), prepend=0)) + np.maximum(0, np.diff(np.log(high + 1e-7), prepend=0))
    if ours:
        beat = 60 / bpm
        n = int(len(low) / FPS / (4 * beat))
        if n < 24:
            raise ValueError("shorter than 24 bars")
        best, b = _grid(t, (low, mid, high), 0.0, beat, n), bpm
        return _ending(best, x, low + mid + high, b)
    # the real tempo near the asked one, and where the beat falls
    tries = np.arange(bpm - 3, bpm + 3, 0.02)
    z = [(flux * np.exp(-2j * np.pi * t * b / 60)).sum() for b in tries]
    k = int(np.argmax(np.abs(z)))
    b, beat = float(tries[k]), 60 / float(tries[k])
    start = (-np.angle(z[k]) / (2 * np.pi)) % 1 * beat
    n = int((t[-1] - start) / (4 * beat))
    if n < 24:
        raise ValueError("shorter than 24 bars")
    # the first beat of the bar is not known: try the four and keep the one the drops land on
    best = None
    for shift in range(4):
        g = _grid(t, (low, mid, high), start + shift * beat, beat, int((t[-1] - start - shift * beat) / (4 * beat)))
        if best is None or g["land"] > best["land"] + 0.5:
            best = g
    return _ending(best, x, low + mid + high, b)


def _ending(best: dict, x: np.ndarray, level: np.ndarray, b: float) -> dict:
    tail = _db([np.mean(x[max(0, int((len(x) / SR - s) * SR)):int((len(x) / SR - s + 1) * SR)] ** 2) for s in (2.5, 4.5)])
    best.pop("land")
    return best | {"bpm": round(b, 2), "ring_out_db": round(float(tail.min() - _db(np.percentile(level, 90))), 1)}


def _grid(t, bands, start: float, beat: float, n: int) -> dict:
    at = start + np.arange(n * 64) * beat / 16
    fine = [np.interp(at, t, e).reshape(n, 64) for e in bands]
    step = [f.reshape(n, 16, 4).mean(2) for f in fine]
    whole, bass = _db(sum(f.mean(1) for f in fine)), _db(fine[0].mean(1))
    ref = np.percentile(bass, 90)
    loud = bass > ref - 4
    drops = []
    for i in range(6, n - 8):
        jump, back = whole[i:i + 4].mean() - whole[i - 4:i].mean(), bass[i:i + 4].mean() - bass[i - 4:i].mean()
        if bass[i:i + 4].mean() > ref - 4 and bass[i - 4:i].mean() < ref - 7 and (not drops or i - drops[-1][0] > 6):
            drops.append((i, float(jump), float(back)))
    pats = np.hstack([_db(s) for s in step])
    pats -= pats.mean(1, keepdims=True)
    rep = [np.corrcoef(pats[i].ravel(), pats[i + 8].ravel())[0, 1] for i in range(n - 8) if loud[i] and loud[i + 8]]
    beatwise = fine[0][loud].reshape(-1, 4, 16).mean((0, 1)) if loud.any() else np.ones(16)
    prof = []
    for s in step:
        p = _db(s[loud]).mean(0) if loud.any() else np.zeros(16)
        prof += list(np.round((p - p.mean()) / (p.std() + 1e-9), 2))
    top = max(drops, key=lambda d: d[1]) if drops else (0, 0.0, 0.0)
    return {"bars": n, "drops": len(drops), "drop_bars": [d[0] for d in drops], "drop_jump_db": round(top[1], 1), "low_return_db": round(top[2], 1),
            "pulse_db": round(float(_db(beatwise.max()) - _db(beatwise.min())), 1), "repeat": round(float(np.median(rep)), 3) if rep else 0.0,
            "quiet_share": round(float((~loud).mean()), 2), "profile": [float(p) for p in prof], "land": max([d[1] for d in drops], default=0.0)}


def alike(profile: list[float], others: list[list[float]]) -> float:
    """How close this groove is to the nearest other song's (1 is the same pattern)."""
    return round(max((float(np.corrcoef(profile, o)[0, 1]) for o in others if len(o) == len(profile)), default=0.0), 3)


def judge(m: dict) -> list[dict]:
    """The notes the critic hands back, worst part first; empty when the song may go on."""
    out = []
    for name, (lo, hi, part, why) in LIMITS.items():
        v = m.get(name)
        if v is None or (name in ("drop_jump_db", "low_return_db") and not m.get("drops")):
            continue
        if (lo is not None and v < lo) or (hi is not None and v > hi):
            out.append({"part": part, "check": name, "value": v, "limit": lo if lo is not None and v < lo else hi, "why": why})
    return out
