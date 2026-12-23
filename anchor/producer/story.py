"""The writer: what the song is about and which words land where.

A club song has room for about a hundred words. They have to tell one thing that happens to one
person: where they are, what changes, and a hook that means something else the second time. The
old club cut kept two lines of the scene and threw the change away. This takes, from a finished
songbook song:

  intro      the opening image, spoken
  verse      the scene (who, where)
  build      the hook, first meaning
  drop       the crowd's words
  breakdown  the change: the lines nearest the end of the story, almost bare
  build2     the hook again, in its later wording when the song has one
  drop2      the crowd's words
  outro      the last line
"""
from __future__ import annotations

import re

from ..songbook import Song, sections, syllables
from ..songbook_club import _bars, _hook_of, chant

MAX_WORDS = 145
MIN_WORDS = 35
# phrases songwriters and the ACE-Step guide name as tells of machine-written words
CLICHES = ("neon", "echoes", "ignite", "embrace the", "rise above", "chasing dreams", "tapestry", "feel the energy",
           "lose control", "into the void", "unleash", "electric dreams", "digital", "in the shadows", "feel the beat",
           "let the music", "heart of the night", "symphony of")

# word in the lyrics -> the sound of that thing (synth.foley). Order is priority.
FOLEY = {
    "steps": ("run", "ran", "running", "sprint", "steps", "step", "walk", "walked", "boots", "boot", "shoes", "sneakers",
              "feet", "gravel", "stairs", "chase", "laces"),
    "waves": ("sea", "ocean", "wave", "waves", "tide", "shore", "shoreline", "swim", "river", "foam", "water"),
    "rain": ("rain", "storm", "thunder", "monsoon", "flood", "drip", "wet"),
    "match": ("match", "fire", "flame", "burn", "burning", "spark", "sparks", "ember", "smoke", "ashes", "lantern", "lanterns"),
    "glass": ("glass", "mirror", "window", "shatter", "bottle", "cracked", "crack"),
    "door": ("door", "doors", "gate", "gates", "lock", "key", "wall", "brick", "cage", "hinges"),
    "train": ("train", "track", "tracks", "rails", "platform", "engine", "station", "metal", "steel", "rust", "iron"),
    "breath": ("breath", "breathe", "lungs", "whisper", "chest", "sleep"),
    "heart": ("heart", "heartbeat", "pulse", "blood", "ribs", "alive"),
    "clock": ("clock", "clocks", "hour", "hours", "midnight", "tick", "ticking"),
}


def _kind(tag: str) -> str:
    return tag.split(":")[0].strip().lower()


def _short(lines: list[str], most: int) -> list[str]:
    """Whole written lines, broken into singable bars, until ``most`` bars are used."""
    out: list[str] = []
    for ln in lines:
        bars = _bars([ln])
        if out and len(out) + len(bars) > most:
            break
        out += bars
    return out


def _closing(lines: list[str], most: int) -> list[str]:
    """The last whole lines of a verse that fit: where its story lands."""
    out: list[str] = []
    for ln in reversed(lines):
        bars = _bars([ln])
        if out and len(out) + len(bars) > most:
            break
        out = bars + out
    return out


def words_for(song: Song) -> dict[str, list[str]]:
    """The words each kind of section sings, from the song's own lyrics, story kept in order."""
    secs = [(_kind(t), ls) for t, ls in sections(song.lyrics) if ls]
    of = lambda *starts: [ls for t, ls in secs if t.startswith(starts)]      # noqa: E731
    verses, hooks = of("verse"), of("hook", "chorus", "final")
    bridge, outro = of("bridge", "breakdown"), of("outro")
    drops = [ln for ls in of("drop") for ln in ls]
    crowd = (drops[0] if len(drops[0].split()) <= 6 else chant(drops[0], 6)) if drops else ""
    first = (of("intro") or [verses[0] if verses else [song.title]])[0]
    turn = bridge[0] if bridge else (verses[-1] if len(verses) > 1 else [])
    turn = _short(turn, 6) if bridge else _closing(turn, 6)
    return {
        "intro": _short(first[:1], 4),
        "verse": _short(verses[0], 8) if verses else [],
        "build": _bars(_hook_of(song, hooks[0] if hooks else [], 2)),
        "drop": [crowd or f"{song.title}!"],
        "break": turn,
        "build2": _bars(_hook_of(song, hooks[-1] if hooks else [], 2)),
        "outro": [outro[0][-1]] if outro else [song.title],
    }


def problems(words: dict[str, list[str]], title: str) -> list[str]:
    """Why these words do not tell a story (empty when they do)."""
    out, flat = [], [ln for part, ls in words.items() if part not in ("drop", "outro") for ln in ls]     # what she sings
    text = " ".join(flat).lower()
    n = len(text.split())
    if n > MAX_WORDS:
        out.append(f"{n} words, more than the {MAX_WORDS} a club song has room for")
    if n < MIN_WORDS:
        out.append(f"only {n} words: no story")
    if not re.search(r"\b(i|i'm|i've|i'll|my|me|we|we're|our|you|you're|your)\b", text):
        out.append("nobody is in it: no I, you or we")
    if not words.get("verse"):
        out.append("no scene in the verse")
    if not words.get("break"):
        out.append("nothing changes: the breakdown has no words")
    elif set(words["break"]) <= set(words.get("verse", [])):
        out.append("the breakdown repeats the verse, so nothing changes")
    hook = set(re.findall(r"[a-z']+", " ".join(words.get("build", [])).lower()))
    if not {w for w in re.findall(r"[a-z']+", title.lower()) if len(w) > 2} & hook:
        out.append("the hook does not say the title")
    found = [c for c in CLICHES if re.search(rf"\b{re.escape(c)}\b", text)]
    if len(found) > 1:
        out.append("stock phrases: " + ", ".join(found))
    long = [ln for ln in flat if syllables(ln) > 14]
    if long:
        out.append(f"too long to sing in a bar: {long[0]!r}")
    return out


def foley_for(song: Song, n: int = 2) -> list[str]:
    """The sounds of the things the song talks about, most mentioned first."""
    ws = re.findall(r"[a-z']+", (song.title + " " + song.about + " " + song.lyrics).lower())
    title = set(re.findall(r"[a-z']+", (song.title + " " + song.about).lower()))
    order = list(FOLEY)
    count = {k: sum(ws.count(w) + 3 * (w in title) for w in v) for k, v in FOLEY.items()}
    best = sorted((k for k in order if count[k]), key=lambda k: (-count[k], order.index(k)))[:n]
    return (best + [k for k in ("breath", "heart") if k not in best])[:n]


SOUND_OF = {"steps": "footsteps", "waves": "waves breaking", "rain": "rain", "match": "a match being struck", "glass": "breaking glass",
            "door": "a door closing", "train": "a train on its rails", "breath": "a breath", "heart": "a heartbeat", "clock": "a clock ticking"}


def moment(foley: list[str]) -> str:
    """The one detail worth a line under the song: the sound left alone in the quiet."""
    return f"for a second everything stops and all that is left is {SOUND_OF[foley[0]]}" if foley else ""
