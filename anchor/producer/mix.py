"""The player and the mixing desk: turns the sheet into sound.

What a caption can only ask for is done here, on the sample: the bass leaves the kick its sixteenth
and swells back between the hits, the sub goes away before a drop and the room goes quiet for a
breath, the drop lands on the one with the hook and a sound not heard before, no eight bars repeat
the last eight, and the second drop is not the first one again.
"""
from __future__ import annotations

import numpy as np
from scipy.signal import butter, sosfiltfilt

from . import india
from . import synth as S
from .score import Score

SR = S.SR
DROPS = ("drop", "drop2", "final")
# Nine rehearsals, each mixed six ways on 2026-12-23 and read back by the speech recogniser: these
# three together lost the fewest words and the fewest titles.
CARVE_DB = 10.0                 # how far the band steps back under her words: this much near 1.4 kHz, 2 to 3 dB at 700 Hz and 3 kHz
CARVE_HZ = (450, 4500)
CLOSE = 0.6                     # how much of the voice's own 2 to 5 kHz is added back, for the consonants
LEVEL = {"kick": 0.76, "drums": 0.28, "bass": 0.66, "rumble": 0.54, "lead": 0.80, "acid": 0.50, "pad": 0.72,
         "string": 0.76, "foley": 0.42, "fx": 0.42, "voice": 0.95,
         "sitar": 0.66, "wind": 0.66, "tabla": 0.78, "tihai": 0.62, "drone": 0.34}
LOW_HEAVY = {"kick": 0.84, "bass": 0.98, "rumble": 0.95, "drums": 0.24, "lead": 0.76, "pad": 0.68}
LEVEL_OF = {"hard": LOW_HEAVY, "acid": LOW_HEAVY}         # hard techno is carried by its low end
HEADROOM = 0.92                 # the loudest thousandth just under the limiter, which then only catches strays
HOLD = 0.65                     # how much of the way the tail behind a kick is brought up to the kick (0 to 1)
RIDE = 0.72                     # how far under its own peak the low end is held
VOICE_OVER = 0.75               # her level against a band that is no longer squashed flat
SLOW = 120                                                                 # BPM under which a bar is long enough to sound empty


class Desk:
    def __init__(self, score: Score):
        self.s, self.n = score, int((score.duration_s + 3.0) * SR)
        self.rs = np.random.default_rng(score.seed + 17)
        self.bus: dict[str, np.ndarray] = {}
        self.kicks: list[float] = []

    def put(self, bus: str, x: np.ndarray, at: float, gain: float = 1.0, pan: float = 0.0) -> None:
        b = self.bus.setdefault(bus, np.zeros((self.n, 2), np.float32))
        i = int(round(at * SR))
        if i < 0:
            x, i = x[-i:], 0
        x = x[: max(0, self.n - i)]
        if not len(x):
            return
        if x.ndim == 1:
            b[i:i + len(x), 0] += x * gain * (1 - max(0, pan))
            b[i:i + len(x), 1] += x * gain * (1 + min(0, pan))
        else:
            b[i:i + len(x)] += x * gain

    def duck(self, depth_db: float, back_s: float) -> np.ndarray:
        """Gain that drops on every kick that really played and is back after ``back_s``."""
        g = np.ones(self.n, np.float32)
        k = np.arange(int(back_s * SR)) / (back_s * SR)
        curve = 1 - (1 - 10 ** (-depth_db / 20)) * (1 - k ** 1.4)
        for at in self.kicks:
            i = int(at * SR)
            m = min(len(curve), self.n - i)
            g[i:i + m] = np.minimum(g[i:i + m], curve[:m])
        a = int(0.002 * SR)
        return np.convolve(g, np.ones(a, np.float32) / a, "same").astype(np.float32)


def play(s: Score, voice: np.ndarray | None = None, stems: bool = False) -> dict:
    """The whole song at 48 kHz stereo: {"mix", "backing", "bus"?}. ``voice`` is the sung track,
    lined up with bar one."""
    d, rs, snd, g = Desk(s), np.random.default_rng(s.seed + 5), s.sound, s.groove
    bar, step, slow = s.bar_s, s.bar_s / 16, s.bpm < SLOW
    ms = {k: v / 1000 for k, v in g["offset_ms"].items()}
    low_root = 28 + (s.root - 4) % 12                                   # E1 to D#2: the bass
    kick_root = low_root if low_root <= 35 else low_root - 5            # the root, or the fourth below it where the root is too high for a kick
    kick = S.kick(S.hz(kick_root), snd["kick_top"], snd["kick_len"], snd["kick_drive"], rs)
    claps = [S.clap(rs, g["clap"] == "half") for _ in range(4)]
    closed = [S.hat(rs, rs.uniform(0.03, 0.05), rs.uniform(0.97, 1.03)) for _ in range(6)]
    opened = [S.hat(rs, step * 2.2, rs.uniform(0.98, 1.02)) for _ in range(4)]
    tuned = S.hz(48 + s.root)
    percs = [S.perc(snd["perc"], rs, tuned * p) for p in (1, 1, 1.5, 0.75, 1.02)]
    hits = {f: [S.foley(f, 0.45, rs) for _ in range(4)] for f in s.foley}
    main_foley = s.foley[0] if s.foley else "heart"
    second = s.foley[-1] if s.foley else "breath"
    when = lambda b, st: b * bar + st * step + (step * (2 * g["swing"] - 1) if st % 2 else 0)      # noqa: E731
    acid_notes: list[tuple] = []
    cut_curve = np.full(d.n, 500.0)
    mute = np.ones(d.n, np.float32)
    highpass = np.zeros(d.n, np.float32)
    thin = np.zeros(d.n, np.float32)
    off = {"stop": 8, "half": 0, "roll": 4}[snd["turn"]]                      # the step the floor drops out on

    ind = s.india
    sa = S.hz(60 + s.root)
    here = {"sitar": 0.0, "bansuri": 0.0, "shehnai": 0.0}                     # the pitch each player's hand is on

    reach = {"sitar": (48, 81), "bansuri": (65, 84), "shehnai": (62, 84)}

    def in_reach(kind: str, tune: list[int]) -> int:
        """How far a whole phrase moves to lie under the player's hand. It moves in one piece: folding
        single notes turned a step down into a leap up."""
        lo, hi = reach[kind]
        return min((-24, -12, 0, 12, 24), key=lambda o: (sum(max(0, lo - m - o, m + o - hi) for m in tune), abs(o)))

    def played(kind: str, midi: int, above: int, at: float, length: float, vel: float, pan: float = 0.0, held: bool = False) -> None:
        """One note by a real player: long ones are slid into or swung, short ones touched from the
        raga's next note, ``above``."""
        hz, last = S.hz(midi), here[kind]
        near = last and 0 < abs(12 * np.log2(hz / last)) <= 5
        slide = last if near and (held or length > 1.6 * step) and rs.random() < (0.85 if kind != "sitar" else 0.55) else None
        grace = S.hz(above) if not slide and length > step and rs.random() < 0.3 else None
        x = india.note(kind, hz, length, rs, start_hz=slide, glide=min(0.16, 0.4 * length), grace_hz=grace,
                       shake=0.35 if held and length > 0.7 else 0.0, soft=kind != "sitar")
        d.put("sitar" if kind == "sitar" else "wind", x, at + rs.normal(0, 0.004), vel * rs.uniform(0.86, 1.0), pan)
        here[kind] = hz

    def gat(b0: int, answer: bool, gain: float, kind: str = "sitar", octave: int = 0, stretch: int = 1, only_bars: int = 2, stroke: bool = False) -> None:
        """The hook as a sitar plays it: the gaps between its notes filled with strokes on the open Sa."""
        degs, taken = s.hook["answer"] if answer else s.hook["degrees"], set()
        steps = s.hook["steps"]
        move = in_reach(kind, [s.pitch(dg, 1 + octave) for st, dg in zip(steps, degs) if st * stretch < 16 * only_bars])
        for k, (st, dg) in enumerate(zip(steps, degs)):
            if st * stretch >= 16 * only_bars:
                break
            nxt = steps[k + 1] if k + 1 < len(steps) else 32
            at = when(b0, st) if stretch == 1 else b0 * bar + st * stretch * step
            played(kind, s.pitch(dg, 1 + octave) + move, s.pitch(dg + 1, 1 + octave) + move, at, min(nxt - st, 6) * stretch * step * 0.98, gain * (1.0 if st % 4 == 0 else 0.88), held=stretch > 1)
            taken |= {st, st + 1}
        for st in range(2, 32, 2) if stroke else ():
            if st not in taken and rs.random() < 0.7:                              # chikari: the high open strings
                d.put("sitar", india.note("sitar", sa * 2, step * 1.5, rs), when(b0, st), gain * 0.3 * rs.uniform(0.7, 1), 0.25)

    def taan(b0: int, gain: float) -> None:
        """The bar that runs down the raga in sixteenths and lands on the next bar's first beat."""
        move = in_reach("sitar", [s.pitch(dg, 1) for dg in [0, *ind["taan"]]])
        for k, dg in enumerate(ind["taan"]):
            played("sitar", s.pitch(dg, 1) + move, s.pitch(dg + 1, 1) + move, when(b0, 4 + k), step * 0.95, gain * (1.0 if k % 4 == 0 else 0.8))
        played("sitar", s.pitch(0, 1) + move, s.pitch(1, 1) + move, (b0 + 1) * bar, 3 * step, gain)

    def theka(b: int, gain: float, other: bool) -> None:
        for st, bol in ind["tabla_b" if other else "tabla"]:
            if st // 16 == b % 2 and (bol != "ge" or st % 4):
                d.put("tabla", india.stroke(bol, rs, sa), when(b, st % 16) + rs.normal(0, 0.002),
                      gain * rs.uniform(0.72, 1.0) * (0.6 if bol in ("te", "re", "ke") else 1.0), rs.uniform(-0.25, 0.25))

    def drone(b0: int, bars: int, gain: float) -> None:
        for k in range(0, bars, 2):                                                 # Sa and Pa, breathing with the bellows
            for semi, v in ((-12, 1.0), (-5 if 7 in india.RAGAS[ind["raga"]]["scale"] else -7, 0.6), (0, 0.5)):
                d.put("drone", india.note("harmonium", sa * 2 ** (semi / 12), min(2 * bar + 0.2, 5.0), rs, soft=True), (b0 + k) * bar, gain * v)

    def hook(b0: int, answer: bool, bright: float, gain: float, octave: int = 0, kind: str | None = None, harmony: bool = False,
             stretch: int = 1, only_bars: int = 2) -> None:
        kind = kind or snd["lead"]
        if ind and kind == "pluck":                                                # the string of these songs is a sitar
            return gat(b0, answer, gain, "sitar", octave, stretch, only_bars)
        degs = s.hook["answer"] if answer else s.hook["degrees"]
        for st, dg, ln in zip(s.hook["steps"], degs, s.hook["lengths"]):
            if st * stretch >= 16 * only_bars:
                break
            at = when(b0, st) if stretch == 1 else b0 * bar + st * stretch * step
            v = gain * rs.uniform(0.86, 1.0) * (1.0 if st % 4 == 0 else 0.9)
            note = s.pitch(dg, 1 + octave)
            if kind == "acid":
                acid_notes.append((at, ln * step, S.hz(note - 12), st % 4 != 0, rs.random() < 0.35))
                if octave or harmony:
                    d.put("lead", S.lead_note("stab", S.hz(note), ln * step, snd, bright, rs), at, v * 0.6)
            else:
                d.put("string" if kind == "pluck" else "lead", S.lead_note(kind, S.hz(note), ln * step * stretch, snd, bright, rs), at, v)
            if harmony:
                d.put("lead", S.lead_note("saw", S.hz(s.pitch(dg + 2, 1 + octave)), ln * step, snd, bright * 0.8, rs), at, v * 0.4)

    def chords(b0: int, bars: int, cut0: float, cut1: float, gain: float) -> None:
        for k in range(0, bars, 2):
            deg = s.turn[(k // 2) % 4]
            notes = [s.pitch(deg + x, 0) for x in (0, 2, 4)] + ([s.pitch(deg + 8, 0)] if (k // 2) % 4 == 3 else [])
            notes = [n - 12 if n > 66 else n for n in notes]                       # keeps the hands close together
            u0, u1 = k / bars, min(1, (k + 2) / bars)
            d.put("pad", S.pad([S.hz(n) for n in notes], 2 * bar + 0.25, cut0 + (cut1 - cut0) * u0, cut0 + (cut1 - cut0) * u1, rs), (b0 + k) * bar, gain)

    for sec in s.sections:
        b0, bars, name = sec.start, sec.bars, sec.name
        t0, t1 = b0 * bar, (b0 + bars) * bar
        is_drop, is_build, i0, i1 = name in DROPS, name.startswith("build"), int(t0 * SR), min(d.n, int(t1 * SR))
        strip = name == "drop2" and snd["drop2"] == "strip"
        u = np.linspace(0, 1, i1 - i0)
        cut_curve[i0:i1] = {"drop": 500 + 1500 * u, "drop2": 700 + 2100 * u, "final": 1200 + 3200 * u, "build": 300 + 1200 * u ** 2,
                            "build2": 300 + 2500 * u ** 2}.get(name, 350 + 350 * u)

        # every sixteen bars of a drop the floor goes away, for a beat or two, or for four bars when
        # more drop is coming: a listener feels it most when it comes back
        breath, lull = [], []
        for i in range(15, bars, 16):
            if is_drop and (i < bars - 1 or name == "drop2"):
                long = bars >= 24 and i == 15 or name == "drop2" and i == bars - 1
                (lull if long else breath).append(b0 + i)
        for b in breath:
            thin[int(when(b, off) * SR):int((b + 1) * bar * SR)] = 1
        for b in lull:
            thin[int((b - 3) * bar * SR):int((b + 1) * bar * SR)] = 1
            d.put("fx", S.riser(3.75 * bar, rs, S.hz(48 + s.root)), (b - 3) * bar, 0.6)
            d.put("impact", S.impact(rs, S.hz(low_root)), (b + 1) * bar, 0.45)
            chords(b - 3, 4, 500, 3600, 0.8)
            hook(b - 3, False, 0.6, 0.9, kind="pluck", stretch=2, only_bars=4)
        lulled = {b - k for b in lull for k in range(4)}

        # -------------------------------------------------- drums and bass, bar by bar
        for i in range(bars):
            b, left = b0 + i, bars - i
            late, phrase_end, eight = i >= bars // 2, i % 8 == 7, i // 8
            kick_on = {"intro": i >= bars // 2 and bars > 4, "verse": True, "verse2": True, "build": i < bars // 2,
                       "break": False, "build2": False, "outro": i < bars // 2}.get(name, True)
            full = is_drop
            bass_on = {"verse": i >= 4 or slow, "verse2": True, "build": i < bars // 2, "outro": i < bars // 4}.get(name, full)
            if kick_on:
                # a slow rap song nods in halves, the claps between; everything else walks on every beat
                # and a fast one switches to halves for every other eight bars of its first drops
                halves = s.kind == "rap" and (slow or name in ("drop", "drop2") and eight % 2)
                beats = [0, 8] if halves else [0, 4, 8, 12]
                if is_drop and phrase_end and left > 1 and len(beats) == 4:
                    beats = [[0, 4, 8], [0, 4, 8, 11], [0, 3, 6, 12]][(eight + s.seed) % 3]       # the bar that turns the corner
                spoken = ind and is_drop and eight % 2 and i % 4 == 3 and not phrase_end      # the kick asks in threes, the tabla answers
                if spoken:
                    beats = [0, 3, 6]
                for st in beats:
                    if b in lulled or b in breath and st >= off:
                        continue
                    at = when(b, st)
                    d.put("kick", kick, at, {"intro": 0.55, "outro": 0.8, "verse": 0.6, "verse2": 0.68, "build": 0.6}.get(name, 1.0))
                    d.kicks.append(at)
                if is_drop and i % 2 and not phrase_end and b not in lulled:
                    for st in g["ghost_kick"]:
                        d.put("drums", S.band(kick, 180) * 0.5, when(b, st), rs.uniform(0.25, 0.4))
            if bass_on:
                line, degs = (g["bass_b"], g["degrees_b"]) if full and eight % 2 else (g["bass"], g["degrees"])
                for k, st in enumerate(line):
                    if st // 16 != b % 2:
                        continue
                    if not (full or slow) and st % 4 != 2 and not (late and st % 4 == 3):
                        continue                                                    # the verse keeps only its bones
                    deg = degs[k] if full else 0
                    f = S.hz(low_root + (12 if deg == 7 else _semi(s, deg)))
                    if full and eight % 2 and i % 8 < 7:                             # every other eight bars the chords walk under the tune
                        f = S.hz(low_root + _semi(s, s.turn[(i // 2) % 4]) - (12 if _semi(s, s.turn[(i // 2) % 4]) > 7 else 0))
                    nxt = next((x for x in line if x > st), 32)
                    length = min(nxt - st, 4 - st % 4, 2) * step * 0.92
                    d.put("bass", S.bass_note(f, length, snd, g["accent"][k % len(g["accent"])]), when(b, st % 16) + ms["bass"], 1.0 if full else 0.5)
            # clap, hats, percussion: each comes in at its own time, never all at once
            clap_in = {"verse": i >= 8 or bars <= 8, "verse2": True, "build": i < bars // 2}.get(name, full and not (strip and i < 8))
            if clap_in:
                for st in ((8,) if (g["clap"] == "half") != (full and eight % 4 == 2) else (4, 12)):
                    d.put("drums", claps[(b + st) % 4], when(b, st) + ms["clap"], rs.uniform(0.86, 1.0))
                if (name == "drop2" and snd["drop2"] == "double" or name == "final") and i % 4 == 3:
                    d.put("drums", claps[b % 4], when(b, 14), 0.55)
            hats_in = {"verse": i >= 4 or slow, "verse2": True, "build": True, "outro": i < bars // 2, "intro": late}.get(name, full)
            if hats_in and not (is_build and left <= 1):
                for st in (2, 6, 10, 14):
                    if g["hat"] == "skip" and st == 10 and b % 2:
                        continue
                    d.put("drums", opened[rs.integers(4)], when(b, st) + ms["hat"], rs.uniform(0.42, 0.55) * (1.0 if full else 0.7), 0.12)
                if full and (eight % 2 or name == "final") or name == "verse2":
                    for st in range(16):
                        if st % 4 != 2 and rs.random() < (0.95 if g["hat"] == "ride" else 0.8):
                            vel = (0.30, 0.13, 0.0, 0.2)[st % 4] * rs.uniform(0.75, 1.15)
                            d.put("drums", closed[rs.integers(6)], when(b, st) + ms["hat"], vel, -0.2)
            perc_in = {"verse": i >= 8, "verse2": True}.get(name, full and (i >= 8 or name != "drop"))
            if perc_in:
                for st in g["perc"]:
                    if st // 16 == b % 2:
                        story = hits.get(main_foley) and st % 16 == g["perc"][0] % 16
                        x = hits[main_foley][rs.integers(4)] if story else percs[rs.integers(5)]
                        d.put("foley" if story else "drums", x, when(b, st % 16) + ms["perc"], rs.uniform(0.35, 0.62) * (1.3 if story else 1), rs.uniform(-0.5, 0.5))
            if ind and b not in lulled and {"verse": i >= 8 or bars <= 8, "verse2": True}.get(name, full):
                alone = full and eight % 2 and i % 4 == 3 and not phrase_end
                theka(b, 1.5 if alone else 0.55 if not full else 1.0 if eight % 2 or name != "drop" else 0.8, bool(eight % 2))
            if phrase_end and (full or name == "verse") and left > 1 and not ind:                 # a fill nobody plays twice
                for k, st in enumerate(sorted(rs.choice([9, 10, 11, 12, 13, 14, 15], 4, replace=False))):
                    d.put("drums", percs[(k + eight) % 5], when(b, int(st)), 0.45 + 0.12 * k, (-0.5, 0.5)[k % 2])
            if is_drop and i % 8 == 0:
                d.put("fx", S.crash(rs), b * bar, 0.8 if i == 0 else 0.4)

        # -------------------------------------------------- tune, chords, story sounds
        if name == "intro":
            d.put("foley", S.foley(main_foley, bars * bar, rs), t0, 0.9)
            if ind:
                drone(b0, bars, 0.8)
            for k in range(2 if bars > 4 else 0, bars, 4):                            # the tune, half remembered
                hook(b0 + k, False, 0.15, 0.55, kind="pluck")
        elif name in ("verse", "verse2"):
            for k in range(6, bars, 8):                                               # it answers the voice, never talks over it
                hook(b0 + k, k % 16 > 8, 0.25, 0.5, kind="pluck" if ind or snd["lead"] == "pluck" else "stab", only_bars=2)
            if slow:                                                                  # a slow verse turns a corner of its own half way
                chords(b0, bars // 2, 250, 450, 0.4)
                chords(b0 + bars // 2, bars - bars // 2, 400, 1900, 0.7)
            elif bars > 8:
                chords(b0 + 8, bars - 8, 400, 1500, 0.6)                              # the second half of the verse opens a door
            if s.kind in ("acid", "psy"):
                _acid_run(s, rs, acid_notes, when, step, b0 + bars // 2, bars // 2, 0.35)
            d.put("foley", S.foley(second, 2 * bar, rs), t0 + 4 * bar, 0.35)
        elif is_build:
            chords(b0, bars, 300, 2600 if name == "build" else 4200, 0.5)
            jhala = in_reach("sitar", [s.pitch(dg, 1) for dg in s.hook["degrees"]]) if ind else 0
            for k in range(0, bars - 2, 2):
                if ind:                                                            # jhala: the tune's note, then three strokes on the high strings
                    for j in range(8):
                        u_ = (k + j / 4) / bars
                        dg = s.hook["degrees"][j % len(s.hook["degrees"])]
                        played("sitar", s.pitch(dg, 1) + jhala, s.pitch(dg + 1, 1) + jhala, when(b0 + k + j // 4, 4 * (j % 4)), step * 1.5, 0.35 + 0.5 * u_)
                        for m_ in (1, 2, 3) if u_ > 0.35 else (2,):
                            d.put("sitar", india.note("sitar", sa * 2, step * 1.2, rs), when(b0 + k + j // 4, 4 * (j % 4) + m_), (0.12 + 0.25 * u_) * rs.uniform(0.75, 1), 0.25)
                    continue
                hook(b0 + k, False, 0.2 + 0.5 * k / bars, 0.4, only_bars=1 if k < bars // 2 else 2)
        elif name == "break":
            d.put("foley", S.foley(second, bars * bar, rs), t0, 0.7)
            if bars >= 16:
                chords(b0, 4, 200, 350, 0.4)                                          # barely there: the floor of an empty room, not a dropout
            chords(b0 + (4 if bars >= 16 else 0), bars - (4 if bars >= 16 else 0), 350, 1700, 0.75)
            for k in range(0, bars, 4):                                               # the tune at half speed, one string
                if ind:                                                            # a breath instrument sings it, the way she would
                    gat(b0 + k, k % 8 == 4, 0.8, ind["wind"], stretch=2, only_bars=4)
                    continue
                hook(b0 + k, k % 8 == 4, 0.35 + 0.3 * k / bars, 0.75, octave=-1 if k < bars // 2 else 0, kind="pluck", stretch=2, only_bars=4)
            if ind:
                drone(b0, bars, 1.0)
            for k in range(4 if bars >= 16 else 0, bars, 2):
                for j, dg in enumerate((0, 4, 2, 7)):                                 # fingers, not a grid: a few ms early or late
                    d.put("sitar" if ind else "string", india.note("sitar", S.hz(s.pitch(s.turn[(k // 2) % 4] + dg, 0)), 1.2, rs) if ind else S.pluck(S.hz(s.pitch(s.turn[(k // 2) % 4] + dg, 0)), 1.3, rs, 0.25), (b0 + k) * bar + j * 4 * step + rs.normal(0, 0.007), 0.3 * rs.uniform(0.7, 1))
        elif is_drop:
            lift = name == "final"
            # sitar and synth trade the drop: eight bars of gat, then the synth asks and the sitar
            # answers; the last drop has both, with the wind on top. Every eighth bar is a run.
            for k in range(0, bars, 2) if ind else ():
                if any(b0 + k + j in lulled for j in (0, 1)) or strip and k < 4:
                    continue
                own = (k // 8) % 2 == 0 or lift
                if k % 8 == 6:
                    gat(b0 + k, True, 0.95, only_bars=1)
                    taan(b0 + k + 1, 0.95)
                elif own or k % 4 == 2:
                    gat(b0 + k, k % 4 == 2, 0.95, stroke=True)
                if lift and k % 4 == 0:
                    gat(b0 + k, k % 8 == 4, 0.6, ind["wind"], stretch=2, only_bars=4)
                if not own and k % 4 == 0 or lift:
                    hook(b0 + k, k % 4 == 2, min(1.0, 0.65 + 0.35 * k / bars), 0.9 if not lift else 0.5)
            for k in range(0, bars, 2) if not ind else ():
                if strip and k < 8:
                    continue
                tone = snd["second"] if k // 8 % 2 and not lift else None             # every eight bars another instrument takes the tune
                quiet = k % 8 == 6 and k // 8 % 2 == 0                               # two bars where something else answers
                if any(b0 + k + j in lulled for j in (0, 1)):
                    continue
                if quiet or tone and k % 4 == 2:                                     # the second instrument asks, a sound from the story answers
                    d.put("foley", hits.get(second, [S.foley(second, 0.45, rs)])[0], (b0 + k) * bar + 4 * step, 0.9)
                    continue
                if k % 16 == 14 and k + 2 < bars:                                     # and the bar that breathes keeps one string
                    hook(b0 + k, True, 0.7, 0.9, kind="pluck")
                    continue
                hook(b0 + k, k % 4 == 2, min(1.0, 0.65 + 0.35 * k / bars + 0.2 * lift), 0.95, octave=1 if (name == "drop2" and snd["drop2"] == "octave" and k >= bars // 2) else 0,
                     harmony=lift, kind=tone)
            if not lift and bars > 8:
                chords(b0 + 8, 8, 700, 2200, 0.5)
            if lift:
                chords(b0, bars, 1500, 5200, 0.55)
            if s.kind in ("acid", "psy") or name != "drop" or ind:             # a 303 under the sitar in every one of these drops
                start = 0 if (strip or ind or s.kind in ("acid", "psy")) else bars // 2
                _acid_run(s, rs, acid_notes, when, step, b0 + start, bars - start, 0.62 if lift else 0.5)
        elif name == "outro":
            d.put("foley", S.foley(main_foley, bars * bar, rs), t0, 0.8)
            hook(b0 + bars // 2, True, 0.25, 0.7, kind="pluck", stretch=2, only_bars=4)
            if ind:
                drone(b0, bars, 0.8)
            home = [S.hz(s.pitch(x, 0)) for x in (0, 2, 4)]
            d.put("pad", S.pad(home, 4 * bar, 900, 250, rs), t1 - 4 * bar, 0.6)        # home, and it rings out
            d.put("string", S.pluck(S.hz(s.pitch(0, 0)), 2.8, rs, 0.4), t1 - bar, 0.8)

        # -------------------------------------------------- the way into a drop
        if is_build:
            gap = (1 if slow else 3 if name == "build2" else 2) * 4 * step          # about a second, whatever the tempo
            d.put("fx", S.riser(bars * bar - gap, rs, S.hz(48 + s.root)), t0, 0.75)
            snare = claps[0]
            for i in range(bars):
                for st in ((0, 8) if i < bars // 4 else (0, 4, 8, 12) if i < bars // 2 else range(0, 16, 2) if i < bars - 2 else range(16)):
                    at = when(b0 + i, st)
                    if at < t1 - gap:
                        p = (i + st / 16) / bars
                        d.put("drums", S.band(snare, 200 + 900 * p), at, (0.18 + 0.5 * p) * rs.uniform(0.85, 1.0))
            j = int((t1 - gap) * SR)
            w = int(0.012 * SR)
            mute[j:i1] = 0.004                                                       # a room that holds its breath, not a dropout
            mute[j - w:j] = np.linspace(1, 0.004, w)
            highpass[i0:j] = np.linspace(0, 1, j - i0) ** 0.7
            highpass[j:i1] = 1
            d.put("foley", hits.get(main_foley, [S.foley("heart", 0.45, rs)])[1], t1 - gap + 2 * step, 0.35)     # one sound alone in the quiet
            d.put("impact", S.impact(rs, S.hz(low_root)), t1, 0.55)
            for st, bol in india.tihai(round(gap / step)) if ind and not slow else ():  # three times, and the third lands on the one
                d.put("tihai", india.stroke(bol, rs, sa), t1 - gap + st * step, 1.0 if bol == "dha" else 0.6)

    if acid_notes:
        d.put("acid", S.acid_line(sorted(_untangle(acid_notes)), d.n, cut_curve, 0.45 + 0.35 * snd["res"], 0.8 + 0.5 * min(snd["drive"], 1.4)), 0.0, 1.0)
    return _desk(s, d, voice, mute, highpass, thin, stems)


def _semi(s: Score, degree: int) -> int:
    return s.pitch(degree, 0) - s.pitch(0, 0)


def _untangle(notes: list[tuple]) -> list[tuple]:
    """One 303 plays one note at a time: of two that start together the hook's (the first written) stays."""
    seen, out = set(), []
    for n in notes:
        k = round(n[0], 3)
        if k not in seen:
            seen.add(k)
            out.append(n)
    out.sort()
    return [(a, min(ln, (out[i + 1][0] - a) if i + 1 < len(out) else ln), f, x, y) for i, (a, ln, f, x, y) in enumerate(out)]


def _acid_run(s: Score, rs, notes: list, when, step: float, b0: int, bars: int, density: float) -> None:
    """Two bars of 303 built round the root and the hook's notes; one step changes every pass."""
    pool = [0, 0, 0, 7] + [x % 7 for x in s.hook["degrees"][:4]]
    line = [(rs.random() < density + (0.25 if st % 4 in (2, 3) else -0.1), int(rs.choice(pool)), rs.random() < 0.35, rs.random() < 0.3) for st in range(32)]
    for i in range(bars):
        if i % 4 == 0:
            j = int(rs.integers(32))
            line[j] = (not line[j][0], int(rs.choice(pool)), True, rs.random() < 0.5)
        for st in range(16):
            on, dg, acc, slide = line[(i % 2) * 16 + st]
            if on:
                notes.append((when(b0 + i, st), step * (1.1 if slide else 0.75), S.hz(s.pitch(dg, 0) - 12), acc, slide))


def _desk(s: Score, d: Desk, voice, mute, highpass, thin, stems: bool) -> dict:
    step, B = s.bar_s / 16, d.bus
    ir = S.room(s.sound["room"], d.rs)
    # the rumble is the kick itself, thrown into a dark room, driven, and pulled back under each hit
    if "kick" in B:
        dark = S.reverb(S.band(B["kick"], hi=260), S.room(0.9, d.rs, 30, 300))
        rum = S.band(dark, 32, 115)
        on = np.zeros(d.n, np.float32)
        for sec in s.sections:
            on[int(sec.start * s.bar_s * SR):int((sec.start + sec.bars) * s.bar_s * SR)] = {"drop": 1, "drop2": 1, "final": 1, "verse": 0.35, "verse2": 0.5}.get(sec.name, 0)
        B["rumble"] = rum.mean(1, keepdims=True).repeat(2, 1) * on[:, None]
    fast, slow, low = d.duck(12, step * 1.05), d.duck(4, step * 2.4), d.duck(13, step * 1.6)
    for bus, g in (("bass", fast), ("rumble", low), ("lead", slow), ("acid", slow), ("pad", slow), ("string", d.duck(2.5, step * 2)), ("foley", d.duck(2, step * 2)),
                   ("sitar", d.duck(3, step * 1.6)), ("wind", d.duck(3, step * 2)), ("tabla", d.duck(4, step)), ("drone", slow)):
        if bus in B:
            B[bus] *= g[:, None]
    if "bass" in B:
        B["bass"] = B["bass"].mean(1, keepdims=True).repeat(2, 1)
    for bus, wet, rep in (("lead", 0.16, 0.30), ("string", 0.30, 0.34), ("acid", 0.06, 0.22), ("pad", 0.22, 0), ("foley", 0.2, 0), ("drums", 0.045, 0),
                         ("sitar", 0.16, 0.22), ("wind", 0.30, 0.30), ("tabla", 0.10, 0), ("tihai", 0.16, 0), ("drone", 0.2, 0)):
        if bus in B:
            x = S.band(B[bus], {"drums": 180, "pad": 160, "lead": 170, "string": 130, "foley": 60, "acid": 150,
                                "sitar": 170, "wind": 250, "tabla": 90, "tihai": 70, "drone": 110}[bus])
            y = x + (S.echo(x, 3 * step) * rep if rep else 0)
            back = S.reverb(y, ir) * wet * 12 ** 0.5
            B[bus] = y + back * d.duck(5, step * 2.4)[:, None]
    peak = {k: np.percentile(np.abs(v[::7]).max(1)[np.abs(v[::7]).max(1) > 1e-3], 98) if (np.abs(v) > 1e-3).any() else 1.0 for k, v in B.items()}
    for k in B:
        B[k] *= (LEVEL | LEVEL_OF.get(s.kind, {})).get(k, 0.5) / peak[k] if k != "impact" else 0.5
        if k not in ("foley", "impact", "tihai"):
            B[k] *= mute[:, None]
    if s.sound.get("back_db"):                                                  # the critic wanted more of a step into the drop
        step_back = np.ones(d.n, np.float32)
        for sec in s.sections:
            if sec.name not in DROPS:
                step_back[int(sec.start * s.bar_s * SR):int((sec.start + sec.bars) * s.bar_s * SR)] = 10 ** (-s.sound["back_db"] / 20)
        for k in B:
            B[k] *= step_back[:, None]
    # the build thins out from the bottom and steps back, so the drop has somewhere to come from
    for k in ("kick", "bass", "drums", "lead", "acid", "pad", "string", "fx", "tabla", "drone"):
        if k in B:
            B[k] = B[k] * (1 - highpass[:, None]) + S.band(B[k], 230) * highpass[:, None] * 0.72
    for k in ("bass", "rumble", "drums"):
        if k in B:
            B[k] = B[k] * (1 - thin[:, None]) + S.band(B[k], 300) * thin[:, None] * {"drums": 0.8, "bass": 0.45}.get(k, 0.0)
    sung = None
    if voice is not None:
        sung = voice_bus(voice, d.n, step, ir)
        a = np.abs(sung).max(1)
        k = int(0.12 * SR)
        e = np.convolve(a, np.ones(k) / k, "same")
        room_for = 1 - 0.38 * np.clip(e / 0.10, 0, 1)
        for b in ("lead", "acid", "pad", "string", "fx", "sitar", "wind", "drone"):                       # everything with a tune makes room for the words
            if b in B:
                B[b] *= room_for[:, None].astype(np.float32)
    # nothing is driven here: until 2026-12-25 the low end went through one overdriven amp and the whole
    # band through a second, 2.6 times over full scale, which squared off the peaks ("too distorted")
    under = sum(B[k] for k in ("kick", "bass", "rumble") if k in B)
    # what holds the low end together is gain riding, not a pedal: the kick's first punch comes down a
    # little and the bass and rumble fill in behind it
    under = S.limit(under, float(np.percentile(np.abs(under[::5]).max(1), 99.5)) * RIDE, 0.004, 0.05)
    backing = under + sum(v for k, v in B.items() if k not in ("kick", "bass", "rumble"))
    if s.sound.get("over_db"):                                                  # the scales found the low end too light (room.balance)
        floor = sosfiltfilt(butter(2, 150, fs=SR, output="sos"), backing, axis=0).astype(np.float32)
        backing = floor + (backing - floor) * 10 ** (-s.sound["over_db"] / 20)
    if s.kind in LEVEL_OF:                                                      # hard and acid: no hole behind the kick, whoever plays there
        backing = S.hold(backing, HOLD)
    if sung is not None:                                                        # the kick keeps its weight and the words their place
        carve = (1 - 10 ** (-CARVE_DB / 20)) * np.clip(e / 0.10, 0, 1)[:, None].astype(np.float32)
        backing = backing - S.band(backing, *CARVE_HZ) * carve
        sung = sung + S.band(sung, 2000, 5000) * CLOSE
        sung = sung * 10 ** (-s.sound.get("over_db", 0) / 40)                   # she follows the band half way down
    # headroom first, then a limiter that turns a peak down and never cuts it off; her voice is in before
    # it, so she and a kick are turned down together and neither flattens the other
    out = S.band(backing, 28)
    k = 0.92 * HEADROOM / (np.percentile(np.abs(out[::5]).max(1), 99.9) + 1e-6)
    bed = S.limit(out * k)
    out = bed if sung is None else S.limit(out * k + sung * 0.9 * VOICE_OVER)
    n = int(s.duration_s * SR) + int(2.5 * SR)
    fade = np.ones(d.n, np.float32)
    fade[n - int(2.0 * SR):n] = np.linspace(1, 0, int(2.0 * SR)) ** 1.5
    fade[n:] = 0
    res = {"mix": (out * fade[:, None])[:n] * 0.96, "backing": bed[:n] * 0.9, "kicks": d.kicks}
    if stems:
        res["bus"] = {k: v[:n] for k, v in B.items()} | ({"voice": sung[:n]} if sung is not None else {})
    return res


def voice_bus(v: np.ndarray, n: int, step: float, ir: np.ndarray) -> np.ndarray:
    """The singer, close: rumble off, evened out, a short room, and the end of a line thrown into an echo."""
    v = v if v.ndim == 2 else np.stack([v, v], 1)
    v = np.concatenate([v, np.zeros((max(0, n - len(v)), 2), np.float32)])[:n]
    v = S.band(v, 120)
    a = np.convolve(np.abs(v).max(1), np.ones(960) / 960, "same") + 1e-5
    ref = np.percentile(a[a > 0.02], 75) if (a > 0.02).any() else 1.0
    v = v * (np.clip(ref / a, 0.4, 2.2) ** 0.5 * (a > ref * 0.03))[:, None].astype(np.float32)
    p = np.percentile(np.abs(v), 99.8) + 1e-6
    v = S.limit(v / p * 0.9, 0.95) * LEVEL["voice"] * 0.62
    return (v + S.reverb(v, ir) * 0.32 + S.echo(v, 3 * step, 0.3, 3) * 0.28).astype(np.float32)
