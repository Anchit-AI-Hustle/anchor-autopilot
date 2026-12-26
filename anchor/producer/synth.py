"""The instruments: drums, bass, 303, leads, pads, risers and the sounds the story talks about.

Synthesised from nothing, so every sound is ANCHOR's own and no sample needs a licence. numba runs
the oscillator and the filter per sample (it comes with librosa, which the song gate needs already).
"""
from __future__ import annotations

import numpy as np
from numba import njit
from scipy.ndimage import minimum_filter1d, uniform_filter1d
from scipy.signal import butter, fftconvolve, sosfilt, sosfiltfilt

SR = 48_000


def hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


@njit(cache=True, fastmath=True)
def _voice(freq, cut, amp, res, square, drive, phase):
    """A band-limited saw (or square) through a four-pole resonant low-pass, sample by sample."""
    n = len(freq)
    out = np.zeros(n, np.float32)
    s1 = s2 = s3 = s4 = 0.0
    p = phase
    for i in range(n):
        dt = freq[i] / 48000.0
        p += dt
        if p >= 1.0:
            p -= 1.0
        v = 2 * p - 1
        if p < dt:
            t = p / dt
            v -= t + t - t * t - 1
        elif p > 1 - dt:
            t = (p - 1) / dt
            v -= t * t + t + t + 1
        if square > 0:
            q = p + 0.5
            if q >= 1:
                q -= 1
            w = 2 * q - 1
            if q < dt:
                t = q / dt
                w -= t + t - t * t - 1
            elif q > 1 - dt:
                t = (q - 1) / dt
                w -= t * t + t + t + 1
            v = v * (1 - square) + square * (v - w) * 0.8
        fc = min(max(cut[i], 30.0), 18000.0)
        g = 1 - np.exp(-2 * np.pi * fc / 48000.0)
        x = np.tanh((v - 4 * res * s4) * drive) / (0.6 + 0.4 * drive)
        s1 += g * (x - s1)
        s2 += g * (s1 - s2)
        s3 += g * (s2 - s3)
        s4 += g * (s3 - s4)
        out[i] = s4 * amp[i]
    return out


def band(x: np.ndarray, lo: float = 0, hi: float = 0, order: int = 2) -> np.ndarray:
    if lo and hi:
        sos = butter(order, [lo, hi], "band", fs=SR, output="sos")
    elif lo:
        sos = butter(order, lo, "high", fs=SR, output="sos")
    else:
        sos = butter(order, hi, "low", fs=SR, output="sos")
    return sosfilt(sos, x, axis=0).astype(np.float32)


def t_(s: float) -> np.ndarray:
    return np.arange(int(s * SR)) / SR


def env(n: int, attack: float, decay: float, curve: float = 4.0) -> np.ndarray:
    """Attack in, then an exponential fall that reaches silence at the end of ``decay``."""
    a, d = max(1, int(attack * SR)), max(1, int(decay * SR))
    e = np.concatenate([np.linspace(0, 1, a), np.exp(-curve * np.linspace(0, 1, d))])
    e = np.concatenate([e, np.zeros(max(0, n - len(e)))])[:n]
    k = min(n, 240)
    e[-k:] *= np.linspace(1, 0, k)
    return e.astype(np.float32)


def noise(n: int, rs) -> np.ndarray:
    return rs.standard_normal(n).astype(np.float32)


@njit(cache=True)
def _release(g, k):
    for i in range(1, len(g)):
        if g[i] > g[i - 1]:
            g[i] = g[i - 1] + (g[i] - g[i - 1]) * k
    return g


def limit(x: np.ndarray, ceiling: float = 0.92, look_s: float = 0.004, release_s: float = 0.12) -> np.ndarray:
    """Turns loud moments down instead of cutting their tops off: the gain is already down when the
    peak arrives and comes back slowly, so the wave keeps its shape."""
    w = max(3, int(look_s * SR)) | 1
    need = np.minimum(1.0, ceiling / (np.abs(x).max(1) + 1e-9))
    g = minimum_filter1d(need, 2 * w + 1)
    g = _release(g.astype(np.float64), 1 - np.exp(-1 / (release_s * SR)))
    g = np.minimum(uniform_filter1d(g, w), need)
    return (x * g[:, None]).astype(np.float32)


def hold(x: np.ndarray, amount: float) -> np.ndarray:
    """The low end held together between the kicks: its level from moment to moment is ridden towards its
    level over two seconds, so the tail fills the gap and nothing is driven. A quiet part stays quiet."""
    low = sosfiltfilt(butter(2, 150, fs=SR, output="sos"), x, axis=0).astype(np.float32)
    power = (low ** 2).mean(1)
    now, around = (uniform_filter1d(power, int(s * SR), mode="nearest") for s in (0.03, 2.0))
    gain = np.where(around > 1e-7, np.clip(((around + 1e-9) / (now + 1e-9)) ** (amount / 2), 0.6, 2.0), 1.0)
    return (x + low * (uniform_filter1d(gain, int(0.01 * SR)) - 1)[:, None]).astype(np.float32)


# ------------------------------------------------------------------- drums
def kick(f0: float, top: float, length: float, drive: float, rs) -> np.ndarray:
    """Three bends in one hit: the beater, the punch and the note. Two stages of drive, like a kick
    pushed through a desk and then a pedal; the note is the song's own root."""
    t = t_(length + 0.16)
    f = f0 + (top - f0) * np.exp(-t / 0.018) + 1400 * np.exp(-t / 0.0022)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR + 0.25)
    e = np.minimum(1, t / 0.0006) * np.where(t < length * 0.55, 1.0, np.exp(-(t - length * 0.55) / (length * 0.33)))
    x = np.tanh(body * e * drive) * 0.8
    x = x + 0.22 * band(x, 700, 4200)
    x += 0.16 * band(noise(len(t), rs), 2500, 9000) * np.exp(-t / 0.004)
    x *= env(len(t), 0.0003, length + 0.15, 1.2)
    return (x / np.abs(x).max()).astype(np.float32)


def clap(rs, half: bool) -> np.ndarray:
    t = t_(0.34)
    e = sum(np.where(t >= d, np.exp(-np.maximum(0, t - d) / 0.006), 0) for d in (0, 0.009, 0.019))
    e = e * 0.6 + np.where(t >= 0.026, np.exp(-np.maximum(0, t - 0.026) / (0.075 if half else 0.05)), 0)
    x = band(noise(len(t), rs), 900, 7500) * e
    if half:
        x += 0.5 * np.sin(2 * np.pi * (185 * t + 6 * (1 - np.exp(-t / 0.01)))) * np.exp(-t / 0.055)      # a snare's body
    return (np.tanh(x * 0.9) / 0.9).astype(np.float32)


def hat(rs, length: float, tone: float = 1.0) -> np.ndarray:
    t = t_(length)
    metal = sum(np.sign(np.sin(2 * np.pi * f * tone * t + k)) for k, f in enumerate((3170, 4210, 5430, 6790, 8120, 9340)))
    x = band((0.12 * metal + noise(len(t), rs)).astype(np.float32), 7000 * min(1.15, tone), 16000)
    return x * env(len(t), 0.0005, length, 5) * 0.5


def perc(kind: str, rs, pitch: float) -> np.ndarray:
    if kind == "metal":
        t = t_(0.22)
        x = sum(np.sin(2 * np.pi * pitch * r * t) * np.exp(-t / d) for r, d in ((3.1, .05), (5.43, .035), (8.21, .02), (11.7, .012)))
        return (np.tanh(x * 1.4) * 0.5).astype(np.float32)
    if kind == "rim":
        t = t_(0.08)
        x = np.sin(2 * np.pi * pitch * 4.2 * t) * np.exp(-t / 0.012) + 0.4 * band(noise(len(t), rs), 1500, 6000) * np.exp(-t / 0.004)
        return (x * 0.8).astype(np.float32)
    t = t_(0.24)
    bend, d = (0.35, 0.05) if kind == "conga" else (0.8, 0.075)
    f = pitch * (1.6 if kind == "conga" else 1.0) * (1 + bend * np.exp(-t / 0.02))
    x = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / d) + 0.12 * band(noise(len(t), rs), 800, 5000) * np.exp(-t / 0.008)
    return np.tanh(x * 1.3).astype(np.float32) * 0.8


# ------------------------------------------------------------------- notes
def bass_note(f: float, length: float, sound: dict, accent: float) -> np.ndarray:
    n = int((length + 0.03) * SR)
    t = np.arange(n) / SR
    fr = np.full(n, f, np.float64)
    cut = 90 + sound["cut"] * accent ** 2 * np.exp(-t / (0.05 + 0.4 * length)) * 0.8
    e = env(n, 0.002, length, 1.3).astype(np.float64)
    sq = {"saw": 0.0, "square": 1.0, "reese": 0.0}[sound["bass"]]
    x = _voice(fr, cut, e, 0.35 * sound["res"], sq, 1.6, 0.0)
    if sound["bass"] == "reese":
        x = 0.6 * x + 0.6 * _voice(fr * 1.008, cut, e, 0.3 * sound["res"], 0.0, 1.6, 0.37)
    x = np.tanh((x + 0.7 * np.sin(2 * np.pi * f * t) * e) * sound["drive"]) / np.tanh(sound["drive"])
    return (x * accent * 0.7).astype(np.float32)


def acid_line(notes: list[tuple], total: int, cut_curve: np.ndarray, res: float, drive: float) -> np.ndarray:
    """A 303: one oscillator for the whole line, so slides glide. notes = (start, length, hz, accent, slide)."""
    freq, amp, cut = np.full(total, 110.0), np.zeros(total), np.full(total, 200.0)
    last = None
    for a, ln, f, acc, slide in notes:
        i, j = int(a * SR), min(total, int((a + ln) * SR))
        if j - i < 400:
            continue
        k = np.arange(j - i) / SR
        freq[i:j] = f if last is None or not slide else f + (last - f) * np.exp(-k / 0.022)
        e = np.minimum(1, k / 0.002) * np.exp(-k / 0.22)
        e[-200:] *= np.linspace(1, 0, 200)
        amp[i:j] = e * (1.0 if acc else 0.72)
        cut[i:j] = cut_curve[i:j] * (0.45 + (1.5 if acc else 0.9) * np.exp(-k / (0.07 if acc else 0.12)))
        last = f
    x = _voice(freq, cut, amp, res, 0.0, 1.3, 0.0)
    y = np.tanh(x * drive) / drive
    return band(y.astype(np.float32), 150)


def lead_note(kind: str, f: float, length: float, sound: dict, bright: float, rs) -> np.ndarray:
    """One hook note, stereo. ``bright`` 0..1 opens it from a memory of the tune to the full thing."""
    if kind == "pluck":
        return pluck(f, length + 0.5, rs, bright)
    if kind == "fm":
        n = int((length + 0.35) * SR)
        t = np.arange(n) / SR
        idx = (1 + 5 * bright) * np.exp(-t / 0.12)
        e = env(n, 0.002, length + 0.3, 3.5)
        return np.stack([np.sin(2 * np.pi * f * d * t + idx * np.sin(2 * np.pi * f * 2.0 * d * t + p)) * e
                         for d, p in ((0.998, 0), (1.002, 0.7))], 1).astype(np.float32) * 0.5
    n = int((length + 0.12) * SR)
    t = np.arange(n) / SR
    bend = 1 + 0.06 * np.exp(-t / 0.03) if kind == "hoover" else np.ones(n)
    vib = 1 + 0.004 * np.sin(2 * np.pi * 5.6 * t) * np.minimum(1, t / 0.25)
    cut = 300 + (1200 + 7500 * bright) * (np.exp(-t / (0.09 if kind == "stab" else 0.35)) * 0.8 + 0.2)
    e = env(n, 0.003, length + 0.1, 1.6 if kind != "stab" else 3.0).astype(np.float64)
    out = np.zeros((n, 2), np.float32)
    spread = sound["detune"] / 1200
    for i, d in enumerate(np.linspace(-1, 1, 5)):
        x = _voice(f * 2 ** (d * spread) * bend * vib, cut, e, 0.25 * sound["res"], 1.0 if kind == "hoover" and i % 2 else 0.0, 1.2, rs.random())
        out[:, 0] += x * (0.5 - 0.42 * d)
        out[:, 1] += x * (0.5 + 0.42 * d)
    if kind == "hoover":
        out += 0.3 * _voice(f / 2 * bend, cut, e, 0.1, 1.0, 1.2, 0.2)[:, None]
    return out * 0.32


@njit(cache=True, fastmath=True)
def _string(burst, n, period, damp):
    out = np.zeros(n, np.float32)
    k = int(period)
    frac = period - k
    for i in range(n):
        x = burst[i] if i < len(burst) else 0.0
        if i > k + 1:
            a = out[i - k] * (1 - frac) + out[i - k - 1] * frac
            b = out[i - k - 1] * (1 - frac) + (out[i - k - 2] if i > k + 2 else 0.0) * frac
            x += damp * (0.62 * a + 0.38 * b)
        out[i] = x
    return out


def pluck(f: float, length: float, rs, bright: float = 0.5) -> np.ndarray:
    """A struck string (Karplus-Strong): the one instrument here that sounds touched by a hand. No two
    notes start from the same noise."""
    n, period = int(length * SR), SR / f - 0.5
    out = []
    for _ in range(2):
        b = band(noise(int(period) + 2, rs), hi=1500 + 7000 * bright * rs.uniform(0.8, 1.2), order=1)
        out.append(_string(b, n, period * rs.uniform(0.9992, 1.0008), 0.9965))
    x = np.stack(out, 1)
    x *= env(n, 0.001, length, 2.5)[:, None]
    return x / (np.abs(x).max() + 1e-6) * 0.55


def pad(freqs: list[float], length: float, cut0: float, cut1: float, rs) -> np.ndarray:
    n = int(length * SR)
    t = np.arange(n) / SR
    e = np.minimum(1, t / min(0.5, length / 4)) * np.minimum(1, (length - t) / min(0.4, length / 4))
    cut = np.linspace(cut0, cut1, n) * (1 + 0.15 * np.sin(2 * np.pi * 0.23 * t + rs.random() * 6))
    out = np.zeros((n, 2), np.float32)
    for f in freqs:
        for d, pan in ((-0.0045, 0.15), (0.0, 0.5), (0.005, 0.85)):
            wob = 1 + d + 0.0012 * np.sin(2 * np.pi * rs.uniform(0.15, 0.5) * t + rs.random() * 6)
            x = _voice(f * wob, cut, e, 0.05, 0.0, 1.0, rs.random())
            out[:, 0] += x * (1 - pan)
            out[:, 1] += x * pan
    return out / max(1, len(freqs)) * 0.7


# -------------------------------------------------------------- transitions
def riser(length: float, rs, f: float) -> np.ndarray:
    n = int(length * SR)
    u = np.linspace(0, 1, n)
    x = np.zeros((n, 2), np.float32)
    raw = np.stack([noise(n, rs), noise(n, rs)], 1)
    edges = np.geomspace(400, 9000, 9)
    for k in range(8):
        w = np.exp(-((u * 8 - k) / 1.3) ** 2)[:, None]
        x += band(raw, edges[k], edges[k + 1]) * w * 2.2
    tone = _voice(f * 2 ** (u * 2), 400 + 6000 * u ** 2, u ** 2 * 0.5, 0.2, 0.0, 1.2, 0.0)
    return (x * (u ** 1.6)[:, None] + 0.35 * tone[:, None]).astype(np.float32) * 0.5


def impact(rs, f0: float) -> np.ndarray:
    t = t_(2.6)
    low = np.sin(2 * np.pi * np.cumsum(f0 + 70 * np.exp(-t / 0.05)) / SR) * np.exp(-t / 0.35)
    air = np.stack([band(noise(len(t), rs), 300, 9000) for _ in range(2)], 1) * np.exp(-t / 0.55)[:, None]
    return (0.7 * low[:, None] + 0.4 * air).astype(np.float32)


def crash(rs) -> np.ndarray:
    t = t_(2.2)
    return (np.stack([band(noise(len(t), rs), 4500, 15000) for _ in range(2)], 1) * np.exp(-t / 0.6)[:, None] * 0.35).astype(np.float32)


# --------------------------------------------------------- the story's sounds
def foley(kind: str, length: float, rs) -> np.ndarray:
    """One hit (short) or a bed (over 2 s) of a real thing, modelled from how it makes its sound."""
    n = int(length * SR)
    t = np.arange(n) / SR
    out = np.zeros(n, np.float32)

    def hits(rate, make, jitter=0.15):
        at = 0.02
        while at < length - 0.05:
            h = make()
            i = int(at * SR)
            m = min(len(h), n - i)
            out[i:i + m] += h[:m] * rs.uniform(0.6, 1)
            at += rate * rs.uniform(1 - jitter, 1 + jitter)

    def grit(d, lo, hi):
        k = int(d * 5 * SR)
        return band(noise(k, rs), lo, hi) * np.exp(-np.arange(k) / SR / d)

    if kind == "steps":
        def step():
            a, b = grit(0.018, 120, 900) * 2.2, grit(0.03, 1800, 7000) * 0.7
            z = np.zeros(max(len(a), len(b) + 1400), np.float32)
            z[:len(a)] += a
            z[1400:1400 + len(b)] += b
            return z
        hits(0.33, step, 0.05)
    elif kind == "rain":
        out += band(noise(n, rs), 1200, 9000) * 0.12
        hits(0.035, lambda: grit(0.004, 1500 * rs.uniform(1, 2), 9000) * 1.2, 0.9)
    elif kind == "waves":
        swell = np.sin(np.pi * np.minimum(1, t / max(0.4, length))) ** 2 if length < 3 else (0.5 + 0.5 * np.sin(2 * np.pi * t / 5.3 - 1.4)) ** 2
        out += band(noise(n, rs), 180, 2400) * swell * 0.9 + band(noise(n, rs), 3000, 9000) * swell ** 3 * 0.35
    elif kind == "match":
        strike = grit(0.09, 2500, 11000)[:n] * 1.5
        out[:len(strike)] += strike
        out += band(noise(n, rs), 300, 1800) * np.minimum(1, t / 0.2) * 0.12
        hits(0.12, lambda: grit(0.003, 2000, 9000) * 1.3, 0.9)
    elif kind == "glass":
        def ring():
            tt = t_(0.35)
            b = rs.uniform(1900, 3400)
            return (sum(np.sin(2 * np.pi * b * r * tt) * np.exp(-tt / d) for r, d in ((1, .09), (1.71, .06), (2.63, .04), (3.9, .02))) * 0.35).astype(np.float32)
        hits(0.5 if length > 2 else 0.05, ring, 0.6)
    elif kind == "door":
        def thud():
            tt = t_(0.4)
            x = np.sin(2 * np.pi * (75 * tt + 3 * (1 - np.exp(-tt / 0.02)))) * np.exp(-tt / 0.07)
            x[:len(grit(0.012, 400, 3500))] += grit(0.012, 400, 3500) * 1.4
            return x.astype(np.float32)
        hits(1.6, thud, 0.3)
    elif kind == "train":
        def clack():
            z = np.zeros(int(0.3 * SR), np.float32)
            for d in (0, 0.085):
                h = perc("metal", rs, 210) * 0.8
                i = int(d * SR)
                m = min(len(h), len(z) - i)
                z[i:i + m] += h[:m]
            return z
        out += band(noise(n, rs), 60, 400) * 0.35
        hits(0.62, clack, 0.02)
    elif kind == "breath":
        cyc = 1.7
        ph = (t % cyc) / cyc
        e = np.where(ph < 0.42, np.sin(np.pi * ph / 0.42) ** 1.5, 0.7 * np.where(ph > 0.5, np.sin(np.pi * (ph - 0.5) / 0.5) ** 1.5, 0))
        out += band(noise(n, rs), 700, 2600) * e * 0.7 + band(noise(n, rs), 3500, 7000) * e * 0.25
    elif kind == "heart":
        def beat():
            tt = t_(0.42)
            a = np.sin(2 * np.pi * (52 * tt + 1.2 * (1 - np.exp(-tt / 0.02)))) * np.exp(-tt / 0.05)
            b = np.where(tt > 0.2, np.sin(2 * np.pi * 62 * tt) * np.exp(-(tt - 0.2) / 0.04), 0)
            return (np.tanh((a + 0.7 * b) * 2)).astype(np.float32)
        hits(0.85, beat, 0.03)
    else:                                              # clock
        hits(0.5, lambda: perc("rim", rs, 420) * 0.7, 0.0)
    return out.astype(np.float32)


# -------------------------------------------------------------------- space
def room(length: float, rs, lo: float = 250, hi: float = 7000) -> np.ndarray:
    n = int(length * 1.4 * SR)
    t = np.arange(n) / SR
    ir = np.stack([band(noise(n, rs), lo, hi) for _ in range(2)], 1) * np.exp(-6.9 * t / length)[:, None]
    ir[:int(0.012 * SR)] *= 0.1
    return (ir / np.sqrt((ir ** 2).sum(0))).astype(np.float32)


def reverb(x: np.ndarray, ir: np.ndarray) -> np.ndarray:
    x = x if x.ndim == 2 else np.stack([x, x], 1)
    return np.stack([fftconvolve(x[:, c], ir[:, c])[:len(x)] for c in range(2)], 1).astype(np.float32)


def echo(x: np.ndarray, time_s: float, feedback: float = 0.45, taps: int = 5) -> np.ndarray:
    """Ping-pong repeats that get darker, for the hook's answers."""
    out, src, d = np.zeros_like(x), x[:, ::-1], int(time_s * SR)
    for k in range(1, taps + 1):
        src = band(src, 300, 5200, 1)[:, ::-1] * feedback
        if k * d < len(x):
            out[k * d:] += src[:len(x) - k * d]
    return out
