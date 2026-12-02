"""What the channel taught the robot: the craft checks and the finishing pass every record gets.

Measured on 2026-09-23 over the audio YouTube serves for all 21 videos (the six-axis
rating in the Rupture Pulse report). The lowest-rated records shared three faults, and
the best-performing one (Engage Gravity, the most views per day) had none of them:

- almost all the energy below 60 Hz, which a phone speaker does not play (Rupture Pulse
  87%, the channel median 47%): on a phone the record is a quiet tick;
- a narrow, near-mono image (width 0.09 against a median 0.28);
- no breakdown: one loop at one level from start to finish (a single 6 s dip), where the
  records people stay with fall away for 10 to 20 s at 10 to 14 dB and come back.

So a generated take must break down and must move, or it is sent back for another seed;
and every master, generated or your own, goes through ``enhance`` first: the sub a little
lower, its harmonics added where a phone can play them, the kick's click and the air
lifted, the image above 250 Hz widened with the bass kept mono. The pass only does as
much as a record needs, and nothing at all to one that already sits in the channel's range.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

SR = 48_000

# the channel's medians on 2026-09-23 (21 videos) and the gates derived from them
MEDIAN = {"phone_share": 0.36, "width": 0.28, "contrast_db": 8.7, "movement": 0.55}
GATE = {"breakdown_s": 8.0, "breakdown_db": 8.0, "movement": 0.30}
TARGET = {"phone_share": 0.28, "width": 0.22}   # where the finishing pass aims, just under the medians


# ------------------------------------------------------------------------ measure
def _spectrum(mono: np.ndarray, sr: int = SR) -> tuple[np.ndarray, np.ndarray]:
    win = np.hanning(8192)
    f = np.fft.rfftfreq(8192, 1 / sr)
    acc = np.zeros(len(f))
    for s in range(0, max(1, len(mono) - 8192), sr // 2):
        seg = mono[s:s + 8192]
        if len(seg) < 8192:
            break
        acc += np.abs(np.fft.rfft(seg * win)) ** 2
    return f, acc


def phone_share(mono: np.ndarray, sr: int = SR) -> float:
    """Share of the audible energy a phone speaker plays: half of 60-250 Hz, all above 250."""
    f, acc = _spectrum(mono, sr)
    tot = acc[(f >= 20) & (f < 16000)].sum() or 1.0
    low = acc[(f >= 60) & (f < 250)].sum()
    high = acc[(f >= 250) & (f < 16000)].sum()
    return float((0.5 * low + high) / tot)


def width(audio: np.ndarray) -> float:
    if audio.ndim == 1 or audio.shape[1] < 2:
        return 0.0
    mid, side = (audio[:, 0] + audio[:, 1]) / 2, (audio[:, 0] - audio[:, 1]) / 2
    return float(np.sqrt((side ** 2).mean()) / (np.sqrt((mid ** 2).mean()) + 1e-9))


def breakdowns(mono: np.ndarray, sr: int = SR, win_s: float = 2.0) -> list[dict]:
    """Stretches at least GATE['breakdown_db'] under the loudest part, away from the edges."""
    n = int(win_s * sr)
    if len(mono) < 6 * n:
        return []
    fr = mono[: len(mono) // n * n].reshape(-1, n)
    rms = 20 * np.log10(np.sqrt((fr ** 2).mean(axis=1)) + 1e-9)
    sm = np.convolve(rms, np.ones(3) / 3, mode="same")
    peak, total = float(np.percentile(sm, 95)), len(sm) * win_s
    out, start = [], None
    for i, q in enumerate(list(sm < peak - GATE["breakdown_db"]) + [False]):
        if q and start is None:
            start = i
        elif not q and start is not None:
            t0, t1 = start * win_s, i * win_s
            if t0 > 0.08 * total and t1 < 0.92 * total:
                out.append({"start": t0, "length": t1 - t0, "depth_db": round(float(sm[start:i].min() - peak), 1)})
            start = None
    return out


def movement(mono: np.ndarray, sr: int = SR) -> float:
    """How much the sound changes from one 16 s block to the next (band energies, z-scored)."""
    from .unique import band_sequence
    seq = band_sequence(mono, sr)
    blocks = [seq[i:i + 32].mean(axis=0) for i in range(0, len(seq) - 32, 32)]
    if len(blocks) < 2:
        return 0.0
    return float(np.mean([np.abs(blocks[i + 1] - blocks[i]).mean() for i in range(len(blocks) - 1)]))


def measure(audio: np.ndarray, sr: int = SR) -> dict:
    mono = audio.mean(axis=1) if audio.ndim == 2 else audio
    n = 2 * sr
    fr = mono[: len(mono) // n * n].reshape(-1, n) if len(mono) >= n else mono[None, :]
    rms = 20 * np.log10(np.sqrt((fr ** 2).mean(axis=1)) + 1e-9)
    body = rms[2:-2] if len(rms) > 6 else rms
    return {"phone_share": round(phone_share(mono, sr), 3), "width": round(width(audio), 3),
            "contrast_db": round(float(np.percentile(body, 95) - np.percentile(body, 10)), 1),
            "movement": round(movement(mono, sr), 3), "breakdowns": breakdowns(mono, sr)}


def gate(m: dict) -> list[str]:
    """Reasons a generated take is sent back. Empty means it passes."""
    fails = []
    real = [b for b in m["breakdowns"] if b["length"] >= GATE["breakdown_s"]]
    if not real:
        fails.append(f"no breakdown (needs {GATE['breakdown_s']:.0f} s at least {GATE['breakdown_db']:.0f} dB under the peak; "
                     "the channel's top record has two)")
    if m["movement"] < GATE["movement"]:
        fails.append(f"one loop start to finish (movement {m['movement']:.2f}, needs {GATE['movement']}; median {MEDIAN['movement']})")
    return fails


# ------------------------------------------------------------------------- enhance
def _band(n: int, sr: int, lo: float, hi: float, edge: float = 0.25) -> np.ndarray:
    """A smooth zero-phase band mask for an rfft of length-n signal (edges a quarter octave)."""
    f = np.fft.rfftfreq(n, 1 / sr)
    lf = np.log2(np.maximum(f, 1.0))
    m = np.ones_like(f)
    if lo > 0:
        m *= np.clip((lf - np.log2(lo)) / edge + 0.5, 0, 1)
    if hi < sr / 2:
        m *= np.clip((np.log2(hi) - lf) / edge + 0.5, 0, 1)
    return m


def _shelf_curve(n: int, sr: int, sub_db: float, pres_db: float, air_db: float) -> np.ndarray:
    f = np.fft.rfftfreq(n, 1 / sr)
    lf = np.log2(np.maximum(f, 1.0))
    g_db = sub_db * np.clip((np.log2(70) - lf) / 0.7, 0, 1)                    # below ~45 Hz, full cut
    g_db += pres_db * np.exp(-((lf - np.log2(3000)) / 0.8) ** 2)                 # the kick's click
    g_db += air_db * np.clip((lf - np.log2(7000)) / 1.0, 0, 1)                   # air
    return 10 ** (g_db / 20)


def enhance(audio: np.ndarray, sr: int = SR, strength: float | None = None) -> tuple[np.ndarray, dict]:
    """The finishing pass. ``strength`` 0..1; by default it is worked out from how far the
    record sits from the targets, so a record already in range is returned untouched."""
    before = measure(audio, sr)
    # tone and width are worked out separately: a record can be wide enough and still inaudible
    # on a phone (Engage Gravity), and widening it further only thins the centre
    gap_phone = max(0.0, (TARGET["phone_share"] - before["phone_share"]) / TARGET["phone_share"])
    gap_width = max(0.0, (TARGET["width"] - before["width"]) / TARGET["width"])
    tone = float(np.clip(gap_phone * 1.25, 0.0, 1.0)) if strength is None else strength
    spread = float(np.clip(gap_width * 1.25, 0.0, 1.0)) if strength is None else strength
    strength = max(tone, spread)
    if strength < 0.05:
        return audio, {"strength": 0.0, "before": before, "after": before}
    x = audio if audio.ndim == 2 else np.stack([audio, audio], axis=1)
    n = len(x)
    mid, side = (x[:, 0] + x[:, 1]) / 2, (x[:, 0] - x[:, 1]) / 2
    M, S = np.fft.rfft(mid), np.fft.rfft(side)
    # harmonics of the 35-80 Hz sub, placed where a phone plays them
    sub = np.fft.irfft(M * _band(n, sr, 35, 80), n)
    peak = np.abs(sub).max() + 1e-9
    harm = np.fft.irfft(np.fft.rfft(np.tanh(6 * sub / peak)) * _band(n, sr, 100, 350), n) * peak
    mid = mid + harm * (10 ** ((-9 + 6 * tone) / 20) if tone > 0 else 0.0)
    # tone and width
    curve = _shelf_curve(n, sr, -5 * tone, 5 * tone, 4.5 * tone)
    M = np.fft.rfft(mid) * curve
    S = S * curve * (1 + 2.5 * spread * _band(n, sr, 250, sr / 2))
    S = S * _band(n, sr, 120, sr / 2)                                               # the bass stays mono
    mid, side = np.fft.irfft(M, n), np.fft.irfft(S, n)
    out = np.stack([mid + side, mid - side], axis=1)
    out = (out / (np.abs(out).max() + 1e-9) * 0.9).astype(np.float32)
    return out, {"strength": round(strength, 2), "tone": round(tone, 2), "spread": round(spread, 2),
                 "before": before, "after": measure(out, sr)}


# ------------------------------------------------------------------------ low end
# Share of the energy under 150 Hz. Outrun Your Shadow, Red Dust Warning and Project Mayhem sit at
# 0.56 to 0.60; the songs of 2026-11-21 to 11-28 came out at 0.66 to 0.90 (Push Past The Red 0.90):
# all kick and rumble, the stabs, the acid and the voice buried (measured 2026-11-29).
# 2026-11-29, later: 66 released tracks by known artists in the six genres measure 0.75 to 0.83, as
# heavy as ours; the favourites (Suno) are the light ones. Anchit: "both", so the target sits
# between the two and only a take heavier than real club techno is turned down.
LOW_TARGET, LOW_LIMIT, LOW_MAX_CUT_DB = 0.70, 0.78, 8.0
# on the mixed take the lows come down only to just inside the limit: on Saddle The Beast a cut to 0.70
# flattened the spectrum enough to fail the gate as noise (noise_score 0.0447 -> 0.0469, limit 0.0462)
LOW_MIX_TARGET = 0.75


def low_share(mono: np.ndarray, sr: int = SR) -> float:
    f, acc = _spectrum(mono, sr)
    return float(acc[(f >= 30) & (f < 150)].sum() / (acc.sum() or 1.0))


def _lowshelf_biquad(x: np.ndarray, sr: int, freq: float, gain_db: float, q: float = 0.7071) -> np.ndarray:
    """Minimum-phase RBJ audio low-shelf biquad: zero pre-ringing on kick transients.
    Uses scipy.signal.lfilter when available, else exact causal impulse-response linear convolution in numpy."""
    A = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * np.pi * freq / sr
    cw, sw = np.cos(w0), np.sin(w0)
    alpha = sw / (2.0 * q)
    two_sqrt_A_alpha = 2.0 * np.sqrt(A) * alpha
    b0 = A * ((A + 1) - (A - 1) * cw + two_sqrt_A_alpha)
    b1 = 2 * A * ((A - 1) - (A + 1) * cw)
    b2 = A * ((A + 1) - (A - 1) * cw - two_sqrt_A_alpha)
    a0 = (A + 1) + (A - 1) * cw + two_sqrt_A_alpha
    a1 = -2 * ((A - 1) + (A + 1) * cw)
    a2 = (A + 1) + (A - 1) * cw - two_sqrt_A_alpha
    b = np.array([b0, b1, b2], dtype=np.float64) / a0
    a = np.array([1.0, a1 / a0, a2 / a0], dtype=np.float64)
    try:
        from scipy.signal import lfilter
        return lfilter(b, a, x.astype(np.float64), axis=0).astype(np.float32)
    except ImportError:
        pass
    # Pure-numpy exact causal impulse response (decays below -140 dB well inside 2048 samples at 48 kHz)
    ir_len = min(max(2048, int(sr * 0.08)), len(x))
    h = np.zeros(ir_len, dtype=np.float64)
    y1 = y2 = 0.0
    b0n, b1n, b2n, a1n, a2n = b[0], b[1], b[2], a[1], a[2]
    for k in range(ir_len):
        x0 = 1.0 if k == 0 else 0.0
        x1 = 1.0 if k == 1 else 0.0
        x2 = 1.0 if k == 2 else 0.0
        y0 = b0n * x0 + b1n * x1 + b2n * x2 - a1n * y1 - a2n * y2
        h[k] = y0
        y2, y1 = y1, y0
    n = len(x)
    n_fft = 1 << int(np.ceil(np.log2(n + ir_len - 1)))
    H = np.fft.rfft(h, n_fft)
    out = np.empty_like(x, dtype=np.float32)
    for c in range(x.shape[1]):
        out[:, c] = np.fft.irfft(np.fft.rfft(x[:, c].astype(np.float64), n_fft) * H, n_fft)[:n].astype(np.float32)
    return out


def balance_low(audio: np.ndarray, sr: int = SR, target: float | None = None) -> tuple[np.ndarray, dict]:
    """A record that is nearly all low end gets its lows turned down to the references' balance
    using a minimum-phase low-shelf biquad around 175 Hz (no zero-phase kick pre-ringing);
    one already in balance is returned untouched."""
    mono = audio.mean(axis=1) if audio.ndim == 2 else audio
    s = low_share(mono, sr)
    if s <= LOW_LIMIT:
        return audio, {"low_share": round(s, 3), "cut_db": 0.0}
    target = LOW_TARGET if target is None else target
    g2 = target * (1 - s) / (s * (1 - target))                    # power gain on the lows that lands on the target
    cut_db = float(min(LOW_MAX_CUT_DB, -10 * np.log10(g2)))
    x = audio if audio.ndim == 2 else audio[:, None]
    out = _lowshelf_biquad(x, sr, freq=175.0, gain_db=-cut_db)
    out = out if audio.ndim == 2 else out[:, 0]
    after = low_share(out.mean(axis=1) if out.ndim == 2 else out, sr)
    return out, {"low_share": round(s, 3), "cut_db": round(cut_db, 1), "after": round(after, 3)}


def enhance_file(src: Path, dst: Path) -> dict:
    from .audio import decode
    from .music import write_wav
    balanced, low = balance_low(decode(src))
    out, info = enhance(balanced)
    info["low"] = low
    write_wav(dst, out)
    return info


def balance_low_file(src: Path, dst: Path) -> dict:
    """The low-end balance on a mixed take. Sitting the drums under the lead (anchor.mixbalance) leaves
    the bass with a bigger share of what remains: Saddle The Beast, 2026-11-27, went from 0.756 on the
    raw take to 0.823 after the drums came down 6 dB, and shipped at 0.82 against a limit of 0.78.
    Writes ``dst`` only when it turned the lows down."""
    from .audio import decode
    from .music import write_wav
    out, info = balance_low(decode(src), target=LOW_MIX_TARGET)
    if info["cut_db"]:
        write_wav(dst, out)
    return info


# ------------------------------------------------------------------------ fizz
def tame_fizz(audio: np.ndarray, sr: int = SR, above: float = 6000.0, target_db: float = -20.0,
              max_cut_db: float = 6.0, n: int = 4096, hop: int = 1024) -> tuple[np.ndarray, dict]:
    """Where noise-like content above ``above`` Hz takes more than ``target_db`` of a frame's
    energy (the white-noise wash Suno leaves over a breakdown, which reads as distortion), that
    band is turned down toward the target, at most ``max_cut_db``, smoothed over 0.2 s. Tonal
    highs (hats, leads) are left alone, and nothing below ``above`` is touched.

    Measured on Project Mayhem (2026-09-23): the breakdowns carried 8-16 kHz noise at -12 to
    -16 dB of the whole spectrum against -22 dB in the drops; this brings them to about -18
    while the drops move by about 1 dB."""
    win = np.hanning(n)
    f = np.fft.rfftfreq(n, 1 / sr)
    w = np.clip((np.log2(np.maximum(f, 1)) - np.log2(above)) / 0.5 + 0.5, 0, 1)
    hi = (f > above) & (f < 16000)          # above ~17 kHz an AAC source is empty, which would zero the flatness
    x = audio if audio.ndim == 2 else audio[:, None]
    starts = list(range(0, max(0, len(x) - n), hop))
    if not starts:
        return audio, {"frames_cut": 0.0, "max_cut_db": 0.0}
    mono = x.mean(axis=1).astype(np.float64)
    cut = np.zeros(len(starts))
    for i, s in enumerate(starts):
        sp = np.abs(np.fft.rfft(mono[s:s + n] * win)) ** 2 + 1e-12
        share = 10 * np.log10(sp[hi].sum() / sp.sum())
        flat = np.exp(np.mean(np.log(sp[hi]))) / np.mean(sp[hi])
        cut[i] = -min(max_cut_db, max(0.0, share - target_db)) * min(1.0, flat / 0.35)
    cut = np.convolve(cut, np.ones(9) / 9, mode="same")
    norm = np.zeros(len(x))
    for s in starts:
        norm[s:s + n] += win ** 2
    out = np.zeros(x.shape, dtype=np.float64)
    for ch in range(x.shape[1]):
        src = x[:, ch].astype(np.float64)
        y = np.zeros(len(src))
        for i, s in enumerate(starts):
            g = 1 - w * (1 - 10 ** (cut[i] / 20))
            y[s:s + n] += np.fft.irfft(np.fft.rfft(src[s:s + n] * win) * g, n) * win
        out[:, ch] = np.where(norm > 1e-3, y / np.maximum(norm, 1e-9), src)
    out = out.astype(np.float32)
    return (out if audio.ndim == 2 else out[:, 0]), {"frames_cut": round(float(np.mean(cut < -1)), 2),
                                                     "max_cut_db": round(float(-cut.min()), 1)}
