"""Whole songs, written by a songwriter, one per drop (Anchit, 2026-11-07: "the songs need proper
theme selection and lyrics which both need to be thought of properly and structurally and
written as humans ... not every song requires a shloka, not every song should have repeated
flows. Need uniqueness, realness and logic. Choose the song name based on theme and lyrics").

``artist/songbook/*.toml`` holds complete songs: a title taken from the hook, a form (story,
revolt, argument, confession, letter, celebration, vibe, dialogue, mantra), the genre groups it
fits, the human voice that sings it, one line on what it is about, and the full lyric sheet with
ACE-Step section tags. Each song is used once. ``artist/songbook/GUIDE.md`` is how they are
written; the line-pool themes (anchor.themes) are only the fallback when the book runs dry.
"""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .config import ROOT
from .util import log

SONGBOOK_DIR = ROOT / "artist" / "songbook"
FORMS = ("story", "revolt", "argument", "confession", "letter", "celebration", "vibe", "dialogue", "mantra")
GROUPS = ("hardtech", "psy", "rap", "hiphop")
MAX_LYRICS = 3000          # a Model B song (Kindness Needs Truth) is long; the brief gives it the time
MODELS = ("A", "B")
# already sung and released before the two models were written down: kept as they went out
RELEASED_BEFORE_MODELS = {"sunrise-at-the-fence"}        # A: Outrun Your Shadow (dense double-time verses), B: Kindness Needs Truth (argument)
LOW_WATER = 15          # fewer unused songs than this and the run says so (a refill is due)
# words a reader of the guide agreed never to write (artist/songbook/GUIDE.md, "Never")
BANNED = re.compile(r"\b(robots?|machines?|systems?|circuits?|codes?|signals?|data|void|neon|cyber|digital|algorithms?)\b",
                    re.I)
SMALL = 4
# words the caption may not carry (tests/test_profile_titles_brief.py DARK, Anchit 2026-10-04: the
# sound stays bouncy and fun); the lyrics may say them, the about line and the voice may not
DARK = ("dark", "menac", "oppressive", "dread", "cold", "hostile", "claustrophob", "gloom",
        "dystopi", "paranoid", "brutal", "fury", "hollow", "exhausted", "grim")
TAG = re.compile(r"^\[([^\]:,]+?)\s*(?:[:,][^\]]*)?\]\s*$")


def bare_tags(lyrics: str) -> str:
    """Section tags without directions: ACE-Step sings a direction written inside a tag
    ("[Intro: whispered]" came out sung, 2026-10-31), so only the section name stays."""
    out = []
    for line in lyrics.strip().splitlines():
        m = TAG.match(line.strip())
        out.append(f"[{m.group(1).strip()[:13]}]" if m else line.rstrip())
    return "\n".join(out) + "\n"


@dataclass(frozen=True)
class Song:
    id: str
    title: str
    form: str
    groups: tuple[str, ...]
    voice: str
    about: str
    lyrics: str
    model: str = "A"
    family: str = ""
    whole: bool = False     # a short story written for the floor: sung as written, never cut to one-liners

    def sung_lines(self) -> list[str]:
        return [ln.strip() for ln in self.lyrics.splitlines() if ln.strip() and not ln.strip().startswith("[")]


@lru_cache(maxsize=4)
def load(directory: Path | str = SONGBOOK_DIR) -> tuple[Song, ...]:
    songs = []
    for path in sorted(Path(directory).glob("*.toml")):
        with open(path, "rb") as fh:
            raw = tomllib.load(fh)
        for s in raw.get("songs", []):
            songs.append(Song(id=s["id"], title=s["title"], form=s["form"], groups=tuple(s["groups"]),
                              voice=s["voice"], about=s["about"], lyrics=bare_tags(s["lyrics"]),
                              model=str(s.get("model", "A")).upper(), family=str(s.get("family", "")),
                              whole=bool(s.get("whole", False))))
    return tuple(songs)


# Anchit, 2026-11-09: "still song themes and titles arent appropriate and logical - restudy how
# to choose these". Measured on his own songs (suno.com/@anchor_at, plays as of 2026-11-09) and
# the two he holds up: Project Mayhem 36 plays, Signal Detected 23, Stay With Me 18, Then Do It
# 18, Silent Transmission 17, Crossing The Threshold 10, Where It Begins 10, Dancing With Demons,
# Outrun Your Shadow, Kindness Needs Truth, Pressure Spiral, Red Dust Warning. Every one is a
# universal, first-person feeling the dance floor can share, named in 1 to 4 words, never a
# question, never a family member, a price or a household object (artist/songbook/GUIDE.md,
# "Themes and titles").
FAMILIES = ("awakening", "defiance", "inner-demons", "drive", "devotion", "escape", "ritual", "truth")
TITLE_MAX_WORDS = 4
QUESTION_START = re.compile(r"^(who|whose|what|why|where|when|how|does|did|do you|can|is|are|will|would)\b", re.I)
SMALL_LIFE = re.compile(r"\b(papa|mama|ma|maa|nani|nana|dadi|dad|mom|mother|father|baby|brother|sister|wife|husband|"
                        r"aunty|uncle|landlord|rupees?|hatchback|scooter|fridge|spatula|collar|plants?|coffee|"
                        r"haircut|barber|rating|stars?|drip|ramesh|night shift)\b", re.I)


def title_problems(s: "Song") -> list[str]:
    """Why a title does not sound like an ANCHOR record (empty when it does)."""
    out, t = [], s.title.strip()
    words = re.findall(r"[A-Za-z0-9'!]+", t)
    if not 1 <= len(words) <= TITLE_MAX_WORDS:
        out.append(f"title has {len(words)} words (1 to {TITLE_MAX_WORDS}, like Project Mayhem or Outrun Your Shadow)")
    if "?" in t or QUESTION_START.search(t):
        out.append("title is a question (his titles state or command: Signal Detected, Then Do It)")
    m = SMALL_LIFE.search(t)
    if m:
        out.append(f"title names a small domestic detail {m.group(0)!r} (keep titles universal)")
    if re.search(r"\d", t):
        out.append("title has a number")
    hook_text = " ".join(
        line for tag, lines in sections(s.lyrics)
        if tag.startswith(("chorus", "hook", "final", "drop"))
        for line in lines
    )
    exact_title = t.lower().rstrip("!")
    if s.lyrics.lower().count(exact_title) < 2:
        out.append("the title is not sung at least twice")
    if exact_title not in hook_text.lower():
        out.append("the title is not sung in a hook, chorus or drop")
    if s.family not in FAMILIES:
        out.append(f"family must be one of {FAMILIES}")
    return out


def problems(songs: tuple[Song, ...]) -> list[str]:
    """Everything that would make a song unfit to sing; empty when the book is clean."""
    out, ids, titles = [], set(), set()
    for s in songs:
        where = f"{s.id} ({s.title})"
        if s.id in ids:
            out.append(f"{where}: id used twice")
        if s.title.lower() in titles:
            out.append(f"{where}: title used twice")
        ids.add(s.id)
        titles.add(s.title.lower())
        if s.model not in MODELS:
            out.append(f"{where}: model must be A or B")
        out += [f"{where}: {p}" for p in shape_problems(s)]
        if s.form not in FORMS:
            out.append(f"{where}: unknown form {s.form!r}")
        if not s.groups or any(g not in GROUPS for g in s.groups):
            out.append(f"{where}: groups must be some of {GROUPS}")
        if len(s.lyrics) > MAX_LYRICS:
            out.append(f"{where}: lyrics {len(s.lyrics)} characters, over {MAX_LYRICS}")
        if s.title.lower() not in s.lyrics.lower():
            out.append(f"{where}: the title is never sung")
        if "[drop" not in s.lyrics.lower():
            out.append(f"{where}: no [Drop] section")
        for field in (s.lyrics, s.voice, s.about, s.title):
            if "—" in field or "–" in field:
                out.append(f"{where}: em or en dash")
                break
        m = BANNED.search(s.lyrics)
        if m:
            out.append(f"{where}: banned word {m.group(0)!r}")
        if re.search(r"\b(robotic|vocoder|auto-?tune|text-to-speech|monotone)\b", s.voice, re.I):
            out.append(f"{where}: the voice must be a person")
        hits = [w for w in DARK if w in (s.voice + " " + s.about).lower()]
        if hits:
            out.append(f"{where}: voice or about line says {hits} (the caption stays bouncy)")
        if s.id not in RELEASED_BEFORE_MODELS:
            out += [f"{where}: {p}" for p in title_problems(s)]
        if s.form == "mantra" and "psy" not in s.groups:
            out.append(f"{where}: mantras belong to psy songs only")
    return out


def _words(title: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z']+", title.lower()) if len(w) >= SMALL}


def structure_signature(song: Song) -> tuple[str, ...]:
    """The ordered section arc; adjacent picks should not reuse the same full arrangement."""
    return tuple(tag.split(":", 1)[0] for tag, _ in sections(song.lyrics))


def pick(songs: tuple[Song, ...], group: str, r, history: list[dict], *, used_titles: list[str] = (),
         avoid_titles: tuple[str, ...] = (), taken=None, recent: int = 10, report: dict | None = None,
         prefer: set[str] | frozenset[str] = frozenset(), last: set[str] | frozenset[str] = frozenset()) -> Song | None:
    """The next song for a drop of ``group``: never used before (by id or title), not a title the
    singer got wrong on an earlier take, not the same form as the song before it, no word
    shared with the last ``recent`` titles, and not an existing song elsewhere (``taken``).
    Songs in ``last`` (no person or no turn in them, producer.story.problems) wait until the rest is used.
    ``history`` is newest first. None when the book has nothing left for the group."""
    used_ids = {d.get("theme") for d in history}
    used = {t.lower() for t in used_titles} | {t.lower() for t in avoid_titles}
    recent_words = set().union(*(_words(d.get("title", "")) for d in history[:recent])) if history else set()
    by_id = {s.id: s for s in songs}
    last_song = next((by_id[d["theme"]] for d in history if d.get("theme") in by_id), None)
    last_form = last_song.form if last_song else None
    last_signature = structure_signature(last_song) if last_song else None
    # hard rap draws on the hip hop songs too (2026-11-20: rap is hard rap, hip hop is no longer a lane)
    wanted = {group, "hiphop"} if group == "rap" else {group}
    fits = [s for s in songs if wanted & set(s.groups) and s.id not in used_ids and s.title.lower() not in used]
    if not fits:
        return None
    left = len(fits)
    if left < LOW_WATER:
        log(f"songbook: only {left} unused {group} songs left; write more (artist/songbook/GUIDE.md)")
    order = list(fits)
    r.shuffle(order)

    # a song whose cinematic shots are all made goes first (``prefer``), then a new form and fresh
    # words, then a new form, then anything
    last_family = next((by_id[d["theme"]].family for d in history if d.get("theme") in by_id), None)
    order.sort(key=lambda s: (s.id in last, s.id not in prefer,
                              bool(last_signature) and structure_signature(s) == last_signature,
                              s.form == last_form, bool(last_family) and s.family == last_family,
                              bool(_words(s.title) & recent_words)))
    report = {} if report is None else report
    report.setdefault("rejected", [])
    for s in order:
        verdict = None
        if taken is not None:
            try:
                verdict = taken(s.title)
            except Exception:  # noqa: BLE001 - a lookup outage must not stop the drop
                verdict = None
            report["checked"] = report.get("checked", 0) + 1
            if verdict:
                log(f"songbook: {s.title!r} is already a song elsewhere, skipped")
                report["rejected"].append(s.title)
                continue
        report["verified"] = None if taken is None else verdict is False
        return s
    return None


def find(song_id: str | None) -> Song | None:
    return next((s for s in load() if s.id == song_id), None) if song_id else None


def vocals_line(song: Song) -> str:
    """The caption's vocal layer for this song: the one person who sings it."""
    return f"Vocals: {short(song.voice, 110)}, natural English"


_DANGLING = frozenset({"a", "an", "the", "with", "of", "in", "on", "to", "for", "and", "or", "by", "from", "at", "into", "that", "every"})


def short(text: str, n: int) -> str:
    """The caption's copy of a long line: whole clauses up to ``n`` characters (the prompt has a
    budget; the full line stays in the book)."""
    if len(text) <= n:
        return text
    cut = text[:n]
    for sep in (", ", "; ", " "):
        if sep in cut:
            res = cut[:cut.rindex(sep)].rstrip(",; ")
            if sep == " ":
                words_list = res.split()
                while len(words_list) > 1 and words_list[-1].lower().strip(",;:") in _DANGLING:
                    words_list.pop()
                res = " ".join(words_list).rstrip(",; ")
            return res
    return cut


def syllables(line: str) -> int:
    """Vowel groups: close enough to sung syllables to measure a verse's density."""
    n = 0
    for w in re.findall(r"[a-z']+", line.lower()):
        groups = re.findall(r"[aeiouy]+", w)
        k = len(groups)
        if w.endswith("e") and k > 1 and not w.endswith(("le", "ee")):
            k -= 1
        n += max(1, k)
    return n


def sections(lyrics: str) -> list[tuple[str, list[str]]]:
    out, tag = [], ""
    for ln in lyrics.splitlines():
        ln = ln.strip()
        if ln.startswith("["):
            tag = ln.strip("[]").lower()
            out.append((tag, []))
        elif ln and out:
            out[-1][1].append(ln)
    return out


def words(song: Song) -> int:
    return sum(len(ln.split()) for ln in song.sung_lines())


def shape_problems(s: Song) -> list[str]:
    """The two models, measured (artist/songbook/GUIDE.md, 2026-11-08). A vibe song is exempt."""
    if s.form == "vibe" or s.id in RELEASED_BEFORE_MODELS:
        return []
    secs = sections(s.lyrics)
    verses = [lines for tag, lines in secs if tag.startswith("verse")]
    hooks = [tag for tag, lines in secs if tag.startswith(("hook", "chorus", "final"))]
    out = []
    if len(verses) < 2:
        out.append("needs at least two verses (the story must move)")
    if not hooks:
        out.append("needs a hook or chorus")
    if not any(tag.startswith("outro") for tag, _ in secs):
        out.append("needs an outro that closes the loop")
    if sum(len(v) >= 8 for v in verses) < 2:
        out.append("needs two full verses of 8 lines or more (a third may be shorter)")
    dense = [syllables(ln) for v in verses for ln in v]
    avg = sum(dense) / len(dense) if dense else 0
    if s.model == "A" and avg < 15:
        out.append(f"Model A verses average {avg:.1f} syllables a line (Outrun Your Shadow: 18 to 20)")
    if s.model == "B":
        if not 11 <= avg <= 18:
            out.append(f"Model B verses average {avg:.1f} syllables a line (Kindness Needs Truth: 12 to 16)")
        if not any(tag.startswith("bridge") for tag, _ in secs):
            out.append("Model B needs a bridge (the turn)")
    return out


def length_s(song: Song, lo: int, hi: int, cap: int = 300) -> int:
    """Enough time to sing every word at the model's pace, with the music around it: Outrun
    Your Shadow sings 330 words in 4:36, Kindness Needs Truth about 600 in 4:10."""
    need = int(75 + words(song) * (0.42 if song.model == "A" else 0.36))
    return max(lo, min(cap, need))
