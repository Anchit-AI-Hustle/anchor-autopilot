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
                "on", "in", "to", "from", "over", "under", "by", "at", "into", "because", "if", "that", "who"}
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


def club_cut(song: Song, group: str = "") -> str:
    """Chants only (Anchit, 2026-11-29, after the 21-song audit: Outrun Your Shadow and Red Dust
    Warning are a few repeated phrases, 27 and 57 heard words; the club cuts of 11-21 to 11-28 sang
    a 36 to 88 word story from second five). The intro and outro are music, each build-up chants
    the title line, each drop is one shout, the breakdown one short phrase. No verses."""
    hooks = hook_lines(song, 2)
    name = chant(hooks[0], 7) or song.title
    if not (_title_words(song.title) & _title_words(name)):
        name = song.title                      # the build-up must say the name the lyric check listens for
    other = (chant(hooks[1], 6) if len(hooks) > 1 else "") or name
    shout = f"{song.title}!"
    parts = [("Intro", []), ("Build-Up", [name]), ("Drop", [shout]), ("Breakdown", [other]),
             ("Build-Up", [name, name]), ("Drop", [shout]), ("Outro", [])]
    text = "\n\n".join(f"[{tag}]\n" + "\n".join(lines) if lines else f"[{tag}]" for tag, lines in parts)
    return bare_tags(text)


def club_vocals_line(song: Song, room: int = 44) -> str:
    """The caption's vocal layer for a club cut. Only who shouts (a man or a woman): the songbook's
    singer ("big female soul belter with a festival ...") was written for a sung song and was cut
    mid-phrase to fit, which sent broken words and the wrong kind of voice to the model."""
    who = "female" if re.search(r"\b(female|woman|women|girl|soprano|alto|contralto)\b", song.voice.lower()) else "male"
    return (f"Vocals: {who} voice, natural English, a short chanted hook only, shouted, chopped and echoed, "
            "no verses, no singing, intro and drops instrumental")


def sung_words(sheet: str) -> int:
    return sum(len(ln.split()) for ln in sheet.splitlines() if ln.strip() and not ln.strip().startswith("["))


RAP_LINE_SYLLABLES = 8       # one short line a bar: 4 to 5 syllables a second at 150 BPM
RAP_VERSE_LINES = 8          # an 8-bar verse


def short_lines(line: str, most: int = RAP_LINE_SYLLABLES) -> list[str]:
    """One long lyric line as lines of at most ``most`` syllables: broken at its commas first, then
    before a joining word (and, where, with ...), never leaving a line that ends on one.
    Move Before Thunder's lines ran 15 to 20 words and the rap came out at 7.5 syllables a second."""
    from .songbook import syllables
    out: list[str] = []
    pieces: list[str] = []
    for x in [x.strip() for x in re.split(r"(?<=[,;:.!?])\s+", line.strip()) if x.strip()]:
        # short clauses share a bar ("Patience, they said,")
        if pieces and syllables(pieces[-1] + " " + x) <= most:
            pieces[-1] += " " + x
        else:
            pieces.append(x)
    for piece in pieces:
        ws = piece.split()
        if syllables(piece) <= most + 2:       # a clause just over a bar stays whole
            out.append(piece)
            continue
        while ws:
            n = len(ws)
            while n > 1 and syllables(" ".join(ws[:n])) > most:
                n -= 1
            if n < len(ws):
                # the latest break that falls before a joining word, else one that leaves no dangling end
                good = [k for k in range(n, 1, -1) if ws[k].lower() in BREAK_BEFORE and ws[k - 1].strip(",").lower() not in DANGLING]
                ok = [k for k in range(n, 0, -1) if ws[k - 1].strip(",").lower() not in DANGLING]
                n = (good or ok or [n])[0]
                if len(ws) - n == 1:           # never a one-word tail
                    n = len(ws) if syllables(" ".join(ws)) <= most + 2 else max(1, n - 1)
                while 1 < n < len(ws) and ws[n - 1].strip(",").lower() in DANGLING:
                    n -= 1
            out.append(" ".join(ws[:n]))
            ws = ws[n:]
    return [x.rstrip(",;:") for x in out]


def rap_cut(song: Song) -> str:
    """A rap song as short bars (Anchit, 2026-11-29: yes to "short lines of 6 to 8 syllables per
    bar"): every verse is its first eight short lines (an 8-bar verse), the hook four, and two drops
    that are music with one chant of at most six words, the second right before the outro (Anchit,
    2026-11-20: "songs like outrun your shadow with better drops")."""
    secs = sections(song.lyrics)
    drops = [lines for tag, lines in secs if _kind(tag).startswith("drop")]
    line = next((ln for d in drops for ln in d), "") or f"{song.title}!"
    shout = chant(line, 6)

    def cut(tag: str, lines: list[str]) -> list[str]:
        k = _kind(tag)
        if k.startswith("drop"):
            return [shout]
        most = 4 if k.startswith(("hook", "chorus", "final")) else 2 if k.startswith(("intro", "outro")) else RAP_VERSE_LINES
        short: list[str] = []
        for ln in lines:                       # whole lines of the song only: a sentence is never cut off
            nxt = short_lines(ln)
            if short and len(short) + len(nxt) > most:
                break
            short += nxt
        return short

    out = [(tag.split(":")[0].strip().title(), cut(tag, lines)) for tag, lines in secs]
    kinds = [_kind(t) for t, _ in out]
    if kinds.count("drop") < 2:
        outro = next((i for i, k in enumerate(kinds) if k.startswith("outro")), len(out))
        if outro and kinds[outro - 1] != "drop":
            out.insert(outro, ("Drop", [shout]))
        else:
            # the one drop already closes the song: the first hook gets its drop too
            hook = next((i for i, k in enumerate(kinds) if k.startswith(("hook", "chorus"))), None)
            if hook is not None and (hook + 1 >= len(kinds) or kinds[hook + 1] != "drop"):
                out.insert(hook + 1, ("Drop", [shout]))
    text = "\n\n".join(f"[{tag}]\n" + "\n".join(lines) if lines else f"[{tag}]" for tag, lines in out)
    return bare_tags(text)


def rap_vocals_line(vocals_line: str) -> str:
    """The rap caption's vocal layer plus how its drops land."""
    return f"{vocals_line}; the drops are kick and bass with one shouted chant"
