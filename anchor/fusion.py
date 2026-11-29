"""How genres become one song: every part of the track is played by exactly one genre.

Anchit, 2026-11-29: "learn properly how to integrate all the individual aspects and elements like
vocals, tempo, beats, audio elements everything - I want to be able to create proper music in the
genres like psychedelic, acid, techno, hard techno, warehouse techno, rap and all mashed up
together also and all individual genres combined together to create multi-genre songs too".

A mashup goes wrong when two genres play the same part: two kicks, a 303 and a psy sequence in
the same octave, a rap over a lead line. So a song is eight parts (artist/elements.toml: kick,
bass, hats, perc, lead, texture, space, vocal) and ``blend`` gives each part to the genre that
owns it most, then makes sure every genre in the mix keeps at least one part it is known for.
Two, three or all six genres go through the same rules:

1. one tempo, inside every genre's own range (``tempo``); one kick, on every beat
2. one bass between the kicks; one backbeat on two and four
3. one lead in the drops; a second strong lead answers in the breakdown and joins the last drop,
   never both at once
4. a rap owns the voice and the lead only answers between its lines
5. the texture and the room come from the genres that are about them (industrial noise,
   psychedelic delays, the warehouse room)
"""
from __future__ import annotations

import tomllib
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ELEMENTS_PATH = ROOT / "artist" / "elements.toml"
PARTS = ("kick", "bass", "hats", "perc", "lead", "texture", "space", "vocal")
ACID_SIXTEENTHS_MAX_BPM = 152     # above this a sixteenth is over ten notes a second: a buzz, not a line


@lru_cache(maxsize=1)
def load() -> dict:
    return tomllib.loads(ELEMENTS_PATH.read_text())


def knows(ids) -> bool:
    return bool(ids) and all(g in load() for g in ids)


def problems() -> list[str]:
    out = []
    for g, e in load().items():
        missing = [p for p in PARTS if p not in e or "say" not in e[p] or "own" not in e[p]]
        if missing:
            out.append(f"{g}: no {', '.join(missing)}")
            continue
        if not any(e[p]["own"] == 3 for p in PARTS):
            out.append(f"{g}: owns no part fully (own = 3)")
        if "per bar" not in e["lead"].get("grid", ""):
            out.append(f"{g}: the lead has no once-per-bar phrase")
        if "two and four" not in e["perc"]["say"]:
            out.append(f"{g}: the percussion has no backbeat on two and four")
        lo, hi = e["tempo"]
        if not 120 <= lo < hi <= 170:
            out.append(f"{g}: tempo {lo}-{hi}")
    return out


def tempo(ids) -> tuple[int, int]:
    """The tempo every genre in the mix can play at: where their ranges overlap, or the middle
    of the gap when they do not."""
    e = load()
    lo, hi = max(e[g]["tempo"][0] for g in ids), min(e[g]["tempo"][1] for g in ids)
    if lo > hi:
        mid = (lo + hi) // 2
        lo, hi = mid - 2, mid + 2
    return lo, hi


def blend(ids) -> dict:
    """part -> the genre that plays it. ``second_lead``: a genre whose lead is as much its sound
    (own 2 or more) and so gets the breakdown and the last drop."""
    ids = list(dict.fromkeys(ids))
    e = load()
    owner = {p: max(ids, key=lambda g: (e[g][p]["own"], -ids.index(g))) for p in PARTS}
    for g in ids:
        if g in owner.values():
            continue
        # a genre left with nothing takes the part it is best at from a genre that has several,
        # never a part its holder owns fully unless there is no other
        held = {h: sum(1 for v in owner.values() if v == h) for h in ids}
        free = [p for p in PARTS if held[owner[p]] > 1]
        soft = [p for p in free if e[owner[p]][p]["own"] < 3] or free
        if soft:
            p = max(soft, key=lambda p: (e[g][p]["own"], -e[owner[p]][p]["own"]))
            owner[p] = g
    second = max((g for g in ids if g != owner["lead"] and e[g]["lead"]["own"] >= 2),
                 key=lambda g: (e[g]["lead"]["own"], -ids.index(g)), default=None)
    return {"genres": ids, "owner": owner, "second_lead": second, "tempo": tempo(ids),
            "rap": "techno_rap" in ids}


def groove(ids, bpm: int) -> str:
    """The rhythm sentence of the prompt: who plays what, on which part of the bar."""
    b, e = blend(ids), load()
    o = b["owner"]
    lead = e[o["lead"]]["lead"]["grid"]
    if o["lead"] == "acid_techno" and bpm > ACID_SIXTEENTHS_MAX_BPM:
        lead = "the 303 in eighth notes with slides, one acid phrase per bar"
    parts = [f"{e[o['kick']]['kick']['say']}, the kick on every beat", e[o["bass"]]["bass"]["say"], e[o["hats"]]["hats"]["say"],
             e[o["perc"]]["perc"]["say"], lead]
    if b["second_lead"] and not b["rap"]:
        parts.append(f"{e[b['second_lead']]['lead']['say']} answer in the breakdown and join the last drop")
    return ", ".join(parts)


def sound(ids) -> str:
    """What sits behind and how the mix is set, for a multi-genre lane's production line."""
    b, e = blend(ids), load()
    o = b["owner"]
    return f"{e[o['space']]['space']['say']}, {e[o['texture']]['texture']['say']} behind"


def table(ids) -> list[tuple[str, str, str]]:
    """(part, genre name, words) for the ledger and the docs."""
    b, e = blend(ids), load()
    return [(p, e[b["owner"][p]]["name"], e[b["owner"][p]][p]["say"]) for p in PARTS]
