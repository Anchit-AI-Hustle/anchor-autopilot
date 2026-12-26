"""The sheet every part of the room shares, and the parts that write music on it.

Everything is numbers on a bar grid of sixteenths, drawn from the song's seed, and compared with the
sheets of recent songs: a groove or a hook too close to one already out is drawn again, so two songs
differ in the pattern itself and not only in the words of a prompt.

Sources for the numbers are in artist/producer_rules.md.
"""
from __future__ import annotations

import random
import re
from dataclasses import asdict, dataclass, field

from . import india

STEPS = 16
NOTES = {"c": 0, "c#": 1, "db": 1, "d": 2, "d#": 3, "eb": 3, "e": 4, "f": 5, "f#": 6, "gb": 6, "g": 7, "g#": 8,
         "ab": 8, "a": 9, "a#": 10, "bb": 10, "b": 11}
SCALES = {"minor": (0, 2, 3, 5, 7, 8, 10), "phrygian": (0, 1, 3, 5, 7, 8, 10), "dorian": (0, 2, 3, 5, 7, 9, 10),
          "major": (0, 2, 4, 5, 7, 9, 11)} | {k: v["scale"] for k, v in india.RAGAS.items()}
# four-chord turns as scale degrees (0 = the tonic): two bars each, eight bars a turn
TURNS = {"minor": ((0, 5, 2, 6), (0, 3, 5, 6), (0, 6, 5, 6), (5, 6, 0, 0), (0, 2, 6, 5), (0, 5, 3, 4)),
         "major": ((0, 4, 5, 3), (5, 3, 0, 4), (0, 2, 3, 4), (3, 4, 5, 0))}


@dataclass
class Section:
    name: str                 # intro verse build drop break build2 drop2 final outro
    bars: int
    start: int = 0            # first bar
    words: list[str] = field(default_factory=list)


@dataclass
class Score:
    title: str
    bpm: float
    key: str
    root: int                 # pitch class
    scale: str
    seed: int
    kind: str                 # hard | acid | psy | rap : which instruments lead
    groove: dict = field(default_factory=dict)
    hook: dict = field(default_factory=dict)
    turn: tuple = (0, 5, 2, 6)
    sections: list[Section] = field(default_factory=list)
    sound: dict = field(default_factory=dict)
    story: str = ""
    singer: str = ""          # who sings it, from the songbook
    shape: str = "classic"
    india: dict = field(default_factory=dict)      # raga, wind, tabla, run: empty where the genre has none

    @property
    def bar_s(self) -> float:
        return 240.0 / self.bpm

    @property
    def bars(self) -> int:
        return sum(s.bars for s in self.sections)

    @property
    def duration_s(self) -> float:
        return self.bars * self.bar_s

    def at(self, name: str) -> Section | None:
        return next((s for s in self.sections if s.name == name), None)

    def pitch(self, degree: int, octave: int = 0) -> int:
        """Midi note of a scale degree (may run past the octave either way) above the root near C3."""
        sc = SCALES[self.scale]
        return 48 + self.root + 12 * (octave + degree // 7) + sc[degree % 7]

    def lyrics(self) -> str:
        tags = {"intro": "Intro", "verse": "Verse", "verse2": "Verse", "build": "Build-Up", "drop": "Drop", "break": "Breakdown",
                "build2": "Build-Up", "drop2": "Drop", "final": "Drop", "outro": "Outro"}
        return "\n\n".join("\n".join([f"[{tags[s.name]}]", *s.words]) for s in self.sections) + "\n"

    def fingerprint(self) -> dict:
        """What makes this song itself: kept in the catalogue so later songs stay clear of it."""
        return {"bass": self.groove["bass"], "perc": self.groove["perc"], "hook_steps": self.hook["steps"],
                "hook_degrees": self.hook["degrees"], "clap": self.groove["clap"],
                "lead": self.sound["lead"], "bass_sound": self.sound["bass"]} | {k: self.india[k] for k in ("raga", "wind") if self.india}

    def as_dict(self) -> dict:
        return asdict(self) | {"duration_s": round(self.duration_s, 2)}


def parse_key(key: str) -> tuple[int, bool]:
    m = re.match(r"\s*([A-Ga-g][#b]?)\s*(maj|min|m\b)?", key or "")
    if not m:
        return 9, True
    return NOTES[m.group(1).lower()], "maj" not in key.lower()


# ------------------------------------------------------------------ groove
# one beat of bass: which of its four sixteenths sound. The first is always the kick's.
CELLS = ((2,), (1, 2, 3), (2, 3), (1, 3), (3,), (1, 2), ())
KIND_CELLS = {"hard": (4, 1, 4, 2, 2, 1, 1), "acid": (2, 3, 4, 3, 2, 2, 1), "psy": (1, 7, 4, 2, 1, 2, 0),
              "rap": (4, 1, 2, 3, 3, 1, 3)}
# how much each sixteenth pulls against the beat (0 on it, most just before it)
PULL = (0, 2, 1, 3)


def pull(steps: list[int]) -> float:
    """Average pull of a bar's hits against the beat: low is stiff, high is lost."""
    return sum(PULL[s % 4] for s in steps) / max(1, len(steps))


def distance(a: list[int], b: list[int], span: int = 2 * STEPS) -> float:
    """Share of the hits two patterns do not have in common (0 same, 1 nothing shared)."""
    a_, b_ = {s % span for s in a}, {s % span for s in b}
    return 1 - len(a_ & b_) / max(1, len(a_ | b_))


def write_groove(kind: str, bpm: float, r: random.Random, past: list[dict] = ()) -> dict:
    """Two bars of bass and percussion around a kick on every beat. Medium pull, the kick's own
    sixteenth left empty, and at least a third of the hits unlike any recent song's."""
    best, best_far = None, -1.0
    for _ in range(400):
        half = [r.choices(CELLS, KIND_CELLS[kind])[0] for _ in range(4)]
        answer = list(half)
        answer[3] = r.choice([c for c in CELLS if c != half[3]])          # bar two answers bar one
        if r.random() < 0.5:
            answer[1] = r.choices(CELLS, KIND_CELLS[kind])[0]
        steps = [4 * b + s for b, cell in enumerate(half + answer) for s in cell]
        if not 9 <= len(steps) <= 22 or not 1.0 <= pull(steps) <= 2.25:
            continue
        hits = r.choice((3, 5, 6, 7))
        turn = r.randrange(16)
        perc = sorted({(i * 16 // hits + turn) % 16 for i in range(hits)} | {16 + (i * 16 // hits + turn + r.choice((0, 0, 2))) % 16
                                                                            for i in range(hits)})
        far = min([min(distance(steps, p["bass"]), 0.5 + distance(perc, p["perc"]) / 2) for p in past if p.get("bass")] or [1.0])
        if far > best_far:
            # the root holds the floor; a fifth, a flat seventh or an octave turns the corner
            degs = []
            for s in steps:
                corner = s >= 24 or (s % 16) >= 14
                degs.append(r.choice((0, 7, 4, 6, 2)) if corner and r.random() < 0.7 else (7 if r.random() < 0.12 else 0))
            best_far = far
            best = {"bass": steps, "degrees": degs, "perc": perc, "far": round(far, 2)}
            if far >= 0.34:
                break
    # the same bass with half its beats rewritten: every other eight bars of a drop plays this one
    for _ in range(50):
        swap = {b: r.choice([c for c in CELLS[:6] if [4 * b + x for x in c] != [s for s in best["bass"] if s // 4 == b]]) for b in (1, 2, 5, 6)}
        other = sorted([(s, d) for s, d in zip(best["bass"], best["degrees"]) if s // 4 not in swap]
                       + [(4 * b + x, r.choice((0, 0, 7, 4))) for b, c in swap.items() for x in c])
        if 1.0 <= pull([s for s, _ in other]) <= 2.25:
            break
    best["bass_b"], best["degrees_b"] = [s for s, _ in other], [d for _, d in other]
    best["accent"] = [round(r.uniform(0.62, 0.8) if s % 4 == 1 else r.uniform(0.85, 1.0), 2) for s in best["bass"]]
    # 150 and up: the head nods at half time, so one big clap a bar is as much groove as two
    best["clap"] = "half" if bpm >= 150 and r.random() < 0.55 else "two-four"
    best["swing"] = round(r.uniform(0.50, 0.54) if bpm >= 145 else r.uniform(0.51, 0.57), 3)
    best["ghost_kick"] = sorted(r.sample((7, 15, 11, 14), k=r.choice((1, 2))))
    best["hat"] = r.choice(("offbeat", "ride", "skip"))
    # each layer sits a hair off the kick, always the same way: feel, not slop (under 10 ms)
    best["offset_ms"] = {"bass": round(r.uniform(-1, 3), 1), "clap": round(r.uniform(-6, 2), 1),
                         "hat": round(r.uniform(-3, 5), 1), "perc": round(r.uniform(0, 8), 1)}
    return best


# -------------------------------------------------------------------- hook
def hook_quality(steps: list[int], degs: list[int]) -> float:
    """How singable two bars are: a repeated note, one real leap answered by a step back, an easy
    range, space to breathe, a little pull against the beat, and an ending that lands."""
    jumps = [b - a for a, b in zip(degs, degs[1:])]
    leaps = [i for i, j in enumerate(jumps) if abs(j) >= 3]
    q = 1.5 * min(2, sum(j == 0 for j in jumps))
    q += 2.0 if len(leaps) == 1 else -1.0 * abs(len(leaps) - 1)
    q += 1.0 if leaps and leaps[0] + 1 < len(jumps) and jumps[leaps[0]] * jumps[leaps[0] + 1] < 0 else 0
    q -= 0.8 * max(0, max(degs) - min(degs) - 7)
    q += 1.0 if 0.6 <= pull(steps) <= 1.7 else -1.0
    q += 1.0 if steps[-1] <= 27 else 0                                    # room before it comes round
    q += 1.0 if degs[-1] % 7 in (0, 2, 4) else -0.5
    q += 0.5 if steps[0] in (0, 2, 3) else 0
    return q


def write_hook(kind: str, r: random.Random, past: list[dict] = ()) -> dict:
    """Two bars, five to nine notes, then an answer that starts the same and ends elsewhere."""
    best, score = None, -99.0
    for _ in range(600):
        n = r.randint(3, 5)
        bar = sorted(r.sample((0, 2, 3, 4, 6, 7, 8, 10, 11, 12, 14), n))
        second = sorted(set(bar[:max(2, n - 2)]) | set(r.sample((6, 8, 10, 11, 12), 1)))
        steps = bar + [16 + s for s in second]
        d, degs = r.choice((0, 2, 4)), []
        for i in range(len(steps)):
            degs.append(d)
            move = r.choices((0, 1, -1, 2, -2, 3, -3, 4), (30, 18, 22, 10, 10, 4, 3, 3))[0]
            d += move if -2 <= d + move <= 7 else -move                    # turns back at the edge of the range, never sticks to it
        q = hook_quality(steps, degs)
        for p in past:
            if p.get("hook_steps"):
                same = 1 - distance(steps, p["hook_steps"])
                tune = [b - a for a, b in zip(degs, degs[1:])]
                old = [b - a for a, b in zip(p["hook_degrees"], p["hook_degrees"][1:])]
                same_tune = sum(a == b for a, b in zip(tune, old)) / max(1, len(tune))
                q -= 6 * max(0.0, (same + same_tune) / 2 - 0.45)
        if q > score:
            score = q
            tail = [degs[-1] + r.choice((-2, -1, 1, 2)), r.choice([x for x in (0, 2, 4, 7) if x != degs[-1]])]     # never the question again
            best = {"steps": steps, "degrees": degs, "answer": degs[:-2] + tail, "quality": round(q, 2)}
    lengths = [b - a for a, b in zip(best["steps"], best["steps"][1:] + [32])]
    hold = r.uniform(0.45, 0.9)
    best["lengths"] = [round(max(0.8, min(6, x * hold)), 2) for x in lengths]
    return best


# ------------------------------------------------------------- arrangement
SHAPES = {
    "classic": (("intro", 8), ("verse", 16), ("build", 8), ("drop", 24), ("break", 16), ("build2", 8), ("drop2", 16), ("final", 16), ("outro", 8)),
    "early": (("intro", 4), ("build", 8), ("drop", 16), ("verse", 16), ("break", 16), ("build2", 8), ("drop2", 16), ("final", 24), ("outro", 8)),
    "peak": (("intro", 8), ("verse", 16), ("build", 8), ("drop", 32), ("break", 16), ("build2", 8), ("final", 24), ("outro", 8)),
    "twice": (("intro", 8), ("verse", 8), ("build", 8), ("drop", 16), ("verse2", 8), ("break", 16), ("build2", 8), ("drop2", 16), ("final", 16), ("outro", 8)),
}


def write_sections(shape: str, bpm: float, words: dict[str, list[str]], want_s: float = 185.0) -> list[Section]:
    """The bar map, every part a multiple of four bars, close to ``want_s`` long."""
    plan = [[n, b] for n, b in SHAPES.get(shape, SHAPES["classic"])]
    bar = 240.0 / bpm
    grow = [n for n in ("drop2", "drop", "final", "verse") if n in dict(SHAPES.get(shape, SHAPES["classic"]))]
    i = 0
    while sum(b for _, b in plan) * bar < want_s - 6 and i < 6:
        next(p for p in plan if p[0] == grow[i % len(grow)])[1] += 8
        i += 1
    # a slow song has fewer bars, not more minutes: the longest part gives up eight at a time
    least = {"intro": 4, "outro": 4, "build": 8, "build2": 8}
    while sum(b for _, b in plan) * bar > want_s + 15:
        long = [p for p in plan if p[1] - (8 if p[1] > 8 else 4) >= least.get(p[0], 8)]
        if not long:
            break
        p = max(long, key=lambda q: q[1])
        p[1] -= 8 if p[1] > 8 else 4
    out, at = [], 0
    for name, bars in plan:
        said = {"verse2": [], "final": words.get("drop", []), "drop2": words.get("drop", [])}.get(name, words.get(name, []))
        out.append(Section(name, bars, at, list(said)))
        at += bars
    if shape == "twice" and words.get("verse"):
        v, half = words["verse"], (len(words["verse"]) + 1) // 2
        next(s for s in out if s.name == "verse").words = v[:half]
        next(s for s in out if s.name == "verse2").words = v[half:]
    return out


KIND_OF = {"hardtech": "hard", "psy": "psy", "rap": "rap", "hiphop": "rap"}


def write(title: str, *, bpm: float, key: str, seed: int, group: str = "hardtech", lane: str = "", shape: str = "classic",
          words: dict | None = None, past: list[dict] = (), want_s: float = 185.0,
          redo: dict | None = None, story: str = "", singer: str = "") -> Score:
    """One song's sheet. ``redo`` counts how often the critic sent a part back, which redraws that
    part alone: a weak groove never costs a good hook."""
    redo = redo or {}
    draw = lambda part: random.Random(f"{seed}:{part}:{redo.get(part, 0)}")       # noqa: E731
    root, minor = parse_key(key)
    kind = "acid" if "acid" in lane and group != "rap" else KIND_OF.get(group, "hard")
    r = draw("harmony")
    scale = r.choices(("minor", "phrygian", "dorian"), {"psy": (3, 3, 2), "acid": (3, 3, 1)}.get(kind, (6, 1, 2)))[0] if minor else "major"
    s = Score(title=title, bpm=float(bpm), key=key, root=root, scale=scale, seed=seed, kind=kind,
              turn=r.choice(TURNS["major" if scale == "major" else "minor"]), story=story, singer=singer)
    if india.belongs(group, bpm):
        s.india = india.write(kind, minor, draw("india"), list(past))
        s.scale, s.turn = s.india["raga"], s.india["turn"]
    s.groove = write_groove(kind, bpm, draw("groove"), list(past))
    s.hook = write_hook(kind, draw("hook"), list(past))
    if s.india:
        s.hook |= {k: india.obey(s.hook[k], s.india["raga"]) for k in ("degrees", "answer")}
    # sent back for its shape: another bar map, and what leads to the drop steps further back
    again, maps = redo.get("sections", 0), list(SHAPES)
    if bpm < 120:
        shape, maps = "twice", ["twice"]                                  # fewer bars, so more turns in them
    else:
        maps.remove("twice")                                              # a drop between two halves of a verse cuts its story in two
    s.shape = maps[(maps.index(shape if shape in maps else "classic") + again) % len(maps)]
    s.sections = write_sections(s.shape, bpm, words or {}, want_s)
    q = draw("sound")
    s.sound = {"second": "", "kick_drive": round(q.uniform(1.4, 2.2) if kind in ("hard", "acid") else q.uniform(1.2, 1.8), 2),
               "kick_len": round(q.uniform(0.20, 0.29), 3), "kick_top": round(q.uniform(190, 420)),
               "lead": q.choice([x for x in {"hard": ("hoover", "stab", "saw"), "acid": ("acid", "stab", "acid"), "psy": ("acid", "fm", "pluck"),
                                             "rap": ("pluck", "stab", "fm")}[kind] if not past or x != past[0].get("lead")]),
               "back_db": 1.5 * again,
               "bass": q.choice(("saw", "square", "reese")), "drive": round(q.uniform(0.7, 1.3), 2),
               "detune": round(q.uniform(6, 22), 1), "cut": round(q.uniform(900, 2600)), "res": round(q.uniform(0.25, 0.7), 2),
               "perc": q.choice(("tom", "conga", "rim", "metal")), "room": round(q.uniform(0.8, 2.2), 2),
               "turn": q.choice(("stop", "half", "roll")), "drop2": q.choice(("octave", "double"))}
    s.sound["second"] = q.choice([x for x in ("hoover", "stab", "saw", "fm", "pluck") if x != s.sound["lead"]])
    return s
