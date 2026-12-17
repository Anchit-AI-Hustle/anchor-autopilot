"""The club cut of a songbook song: how acid, hard and psychedelic techno actually use a voice.

Anchit, 2026-11-15: "all songs dont need to have constant lyrics throughout the song - that is
probably stopping the best acid techno and hard techno flows and even in the drops".

What the genres do (artist/genres.toml, artist/songbook/GUIDE.md "Club cut"):
- hard techno and acid techno are built from the kick, the rumble and the 303. New elements
  come every 8 bars, sections are short, and a voice is a tool: a spoken line, a chant, a
  shouted one-shot, never a sung song from start to finish;
- hardstyle and rawstyle: a sparse intro, spoken or MC vocals in the mid-intro and the break,
  then the climax carried by the kick and the lead with no lyrics over it;
- ACE-Step 1.5 turns a section marker with no words under it into an instrumental passage,
  but an empty chorus becomes silence, so instrumental parts use drop, build-up and breakdown
  markers and every drop carries one short shout to keep the model from dropping out.

So for the chant lanes (hard tech and psy groups) the book's full song becomes:
one intro line, half a verse, a build-up on the hook, an instrumental drop with the title
shouted once, a breakdown (the bridge or the second verse, four lines), the hook again, the
second drop, a two-line outro. Roughly 20 sung bars in a 3 to 4 minute track: the music runs
the floor, the words land where a crowd can hear and shout them back. Rap and hip hop lanes
keep their full verses: there the words are the genre.
"""
from __future__ import annotations

import re

from .songbook import Song, bare_tags, sections

CLUB_MAX_WORDS = 95


def _kind(tag: str) -> str:
    return tag.split(":")[0].strip().lower()


def _first(secs, *starts: str) -> list[str]:
    for tag, lines in secs:
        if _kind(tag).startswith(starts) and lines:
            return lines
    return []


def _nth_verse(secs, n: int) -> list[str]:
    verses = [lines for tag, lines in secs if _kind(tag).startswith("verse") and lines]
    return verses[n] if len(verses) > n else []


def _title_words(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z']+", title.lower()) if len(w) > 2}


def hook_lines(song: Song, n: int) -> list[str]:
    """Up to ``n`` hook lines, the one that carries the title first: the build-up must say the
    name the lyric check listens for."""
    secs = sections(song.lyrics)
    hook = _first(secs, "chorus", "hook", "final")
    if not hook:
        return [song.title]
    tw = _title_words(song.title)
    ranked = sorted(range(len(hook)), key=lambda i: (-len(tw & set(re.findall(r"[a-z']+", hook[i].lower()))), i))
    keep = sorted(ranked[:n])
    return [hook[i] for i in keep]


def _budget(lines: list[str], words: int, least: int = 2) -> list[str]:
    """Lines from the top until ``words`` are used (at least ``least`` lines): a dense rap-model
    verse gives two lines, a sung verse four."""
    out, n = [], 0
    for ln in lines:
        n += len(ln.split())
        if out and len(out) >= least and n > words:
            break
        out.append(ln)
    if len(out) > 2 and len(out) % 2:
        out.pop()   # whole couplets: a quote or a rhyme is never cut in half
    return out


BREAK_BEFORE = {"and", "but", "then", "so", "or", "where", "when", "while", "till", "until", "with", "like", "as", "for",
                "on", "in", "to", "from", "over", "under", "by", "at", "into", "because", "if", "that", "who", "than",
                "past", "through", "without", "before", "after", "behind", "beside", "between", "off", "out", "down"}
DANGLING = {"a", "an", "and", "the", "with", "of", "who", "in", "on", "over", "his", "her", "to", "for", "but", "or",
            "my", "your", "our", "their", "that", "then", "so", "as", "at", "from", "into", "is", "are", "i", "we"}


def chant(line: str, words: int = 6) -> str:
    """A line as a chant a crowd can shout back: its first clause when that is short enough, else
    its first words, never ending on a dangling one ("" when nothing whole fits)."""
    clause = re.split(r"[,;:.!?]", re.sub(r"[\"()]", "", line).strip())[0].split()
    if len(clause) <= words:
        return " ".join(clause)
    ws = clause[:words]
    while ws and ws[-1].lower() in DANGLING:
        ws.pop()
    return " ".join(ws) if len(ws) >= 3 and len(clause) - len(ws) >= 3 and clause[len(ws)].lower() in BREAK_BEFORE else ""


SPEAKER = re.compile(r"^\W*((?:the |my |a )?[\w']+) (said|says|say|growls|growled|howls|asks|asked|whispers|laughs|shouts|"
                     r"answers|replies|tells|told)\b", re.I)


def _speaker(line: str) -> str:
    m = SPEAKER.match(line)
    return m.group(1).lower() if m else ""


def story_lines(lines: list[str], n: int = 2, closing: bool = False) -> list[str]:
    """``n`` whole lines of a verse that still make sense alone. An argument keeps both sides (the
    first line of each voice: Hinges Give Way sang only "He said", Move Before Thunder only what
    Doubt says, and neither got its answer); a last verse gives its closing lines, where the story
    lands; any other verse its opening ones."""
    if closing or not lines:
        return lines[-n:]
    who = [_speaker(ln) for ln in lines]
    voices = [w for w in dict.fromkeys(who) if w]
    if len(voices) >= 2 and who[0]:            # an argument from its first line; a story that quotes someone later opens as written
        return [lines[i] for i in sorted(who.index(v) for v in voices[:n])]
    return lines[:n]


def _hook_of(song: Song, lines: list[str], n: int = 2) -> list[str]:
    """Up to ``n`` whole lines of one hook, the line that carries the title first."""
    if not lines:
        return [song.title]
    tw = _title_words(song.title)
    ranked = sorted(range(len(lines)), key=lambda i: (-len(tw & set(re.findall(r"[a-z']+", lines[i].lower()))), i))
    out = [lines[i] for i in sorted(ranked[:n])]
    return out if any(tw & _title_words(ln) for ln in out) else [song.title, *out[:n - 1]]


def _bars(lines: list[str]) -> list[str]:
    return [bar for ln in lines for bar in short_lines(ln)]


def club_cut(song: Song, group: str = "", shape: str = "classic") -> str:
    """A concise, story-led club edit with a shape-specific hook/drop sequence."""
    secs = sections(song.lyrics)
    verses = [lines for tag, lines in secs if _kind(tag).startswith("verse") and lines]
    hooks = [lines for tag, lines in secs if _kind(tag).startswith(("chorus", "hook", "final")) and lines]
    scene = (_first(secs, "intro") or (verses[0] if verses else []))[:1]
    hook = _hook_of(song, hooks[0] if hooks else [])
    last_hook = _hook_of(song, hooks[-1] if hooks else [])
    drops = [lines for tag, lines in secs if _kind(tag).startswith("drop") and lines]
    drop1 = chant(next((ln for lines in drops for ln in lines), ""), 6) or f"{song.title}!"
    drop2 = chant(next((ln for lines in reversed(drops) for ln in reversed(lines)), ""), 6) or drop1
    bridge = _first(secs, "bridge")
    turn = _budget(bridge, 24) if bridge else (verses[-1][-1:] if verses else [])
    outro_lines = _first(secs, "outro")
    outro = [ln for ln in outro_lines[-1:] if len(ln.split()) <= 5]
    if not outro and outro_lines:
        closing = chant(outro_lines[-1], 6)
        outro = [closing or song.title]

    def _render(h1: list[str], t_lines: list[str], h2: list[str]) -> str:
        blocks = {
            "intro": ("Intro", []),
            "verse": ("Verse", _bars(scene)),
            "build1": ("Build-Up", h1),
            "drop1": ("Drop", [drop1]),
            "breakdown": ("Breakdown", _bars(t_lines)),
            "build2": ("Build-Up", h2),
            "drop2": ("Drop", [drop2]),
            "outro": ("Outro", outro),
        }
        orders = {
            "classic": ("intro", "verse", "build1", "drop1", "breakdown", "build2", "drop2", "outro"),
            "early": ("intro", "build1", "drop1", "verse", "breakdown", "build2", "drop2", "outro"),
            "peak": ("intro", "verse", "breakdown", "build1", "drop1", "build2", "drop2", "outro"),
            "twice": ("intro", "verse", "drop1", "breakdown", "build1", "drop2", "build2", "outro"),
        }
        parts = [blocks[k] for k in orders.get(shape, orders["classic"])]
        return bare_tags("\n\n".join(f"[{tag}]\n" + "\n".join(lines) if lines else f"[{tag}]"
                                     for tag, lines in parts))

    text = _render(hook, turn, last_hook)
    if sung_words(text) > CLUB_MAX_WORDS and len(last_hook) > 1:
        last_hook = _hook_of(song, hooks[-1] if hooks else [], 1)
        text = _render(hook, turn, last_hook)
    if sung_words(text) > CLUB_MAX_WORDS and len(hook) > 1:
        hook = _hook_of(song, hooks[0] if hooks else [], 1)
        text = _render(hook, turn, last_hook)
    if sung_words(text) > CLUB_MAX_WORDS and bridge:
        turn = _budget(bridge, 14)
        text = _render(hook, turn, last_hook)
    return text



def rap_cut(song: Song, shape: str = "classic") -> str:
    """Short, story-preserving rap edit; the hook and drops move with the chosen arrangement."""
    secs = sections(song.lyrics)
    drops = [lines for tag, lines in secs if _kind(tag).startswith("drop")]
    line = next((ln for d in drops for ln in d), "") or f"{song.title}!"
    shout = chant(line, 6) or f"{song.title}!"

    last_verse = next((tag for tag, lines in reversed(secs) if _kind(tag).startswith("verse") and lines), "")
    if sum(1 for tag, _ in secs if _kind(tag).startswith("verse")) < 2:
        last_verse = ""

    def cut(tag: str, lines: list[str]) -> list[str]:
        k = _kind(tag)
        if k.startswith("drop"):
            return [shout]
        most = 4 if k.startswith(("hook", "chorus", "final")) else 2 if k.startswith(("intro", "outro")) else RAP_VERSE_LINES
        if k.startswith("verse"):
            return _bars(story_lines(lines, 2, closing=tag == last_verse))
        if k.startswith(("hook", "chorus", "final")):
            lines = _hook_of(song, lines, 2)
        short: list[str] = []
        for ln in lines:
            nxt = short_lines(ln)
            if short and len(short) + len(nxt) > most:
                break
            short += nxt
        return short

    out = [(tag.split(":")[0].strip().title(), cut(tag, lines)) for tag, lines in secs]
    kinds = [_kind(t) for t, _ in out]
    if sum(1 for k in kinds if k.startswith("drop")) < 2:
        outro = next((i for i, k in enumerate(kinds) if k.startswith("outro")), len(out))
        if outro and not kinds[outro - 1].startswith("drop"):
            out.insert(outro, ("Drop", [shout]))
        else:
            hook = next((i for i, k in enumerate(kinds) if k.startswith(("hook", "chorus"))), None)
            if hook is not None and (hook + 1 >= len(kinds) or not kinds[hook + 1].startswith("drop")):
                out.insert(hook + 1, ("Drop", [shout]))

    if shape != "classic":
        def group(prefixes):
            return [item for item in out if _kind(item[0]).startswith(prefixes)]
        intro = group(("intro",))
        verses = group(("verse",))
        hooks = group(("hook", "chorus", "final"))
        drops = group(("drop",))
        bridges = group(("bridge", "breakdown", "pre", "build"))
        outro = group(("outro",))
        known = {id(x) for x in intro + verses + hooks + drops + bridges + outro}
        other = [x for x in out if id(x) not in known]
        if shape == "early":
            out = intro + hooks[:1] + verses[:1] + drops[:1] + verses[1:] + bridges + hooks[1:] + drops[1:] + other + outro
        elif shape == "peak":
            out = intro + verses[:1] + bridges[:1] + hooks[:1] + drops[:1] + verses[1:] + bridges[1:] + hooks[1:] + drops[1:] + other + outro
        elif shape == "twice":
            out = intro + verses[:1] + drops[:1] + hooks[:1] + verses[1:] + bridges + drops[1:] + hooks[1:] + other + outro
    text = "\n\n".join(f"[{tag}]\n" + "\n".join(lines) if lines else f"[{tag}]" for tag, lines in out)
    return bare_tags(text)



def rap_vocals_line(vocals_line: str) -> str:
    """The rap caption's vocal layer plus how its drops land."""
    return f"{vocals_line}; the drops are kick and bass with one shouted chant"
