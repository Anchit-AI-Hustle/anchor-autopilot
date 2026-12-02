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


def club_cut(song: Song, group: str = "") -> str:
    """The song's story in a few whole lines (Anchit, 2026-11-30: "no logic in the song themes and
    song lyrics"). The chants-only cut of 11-29 sang the title five times and one loose phrase
    ("Saddle the beast", "Don't cage it") under a description that promised a story. Now every line
    is one the writer wrote, in the order the story runs: the intro is music, one line sets the
    scene, the build-up is the hook, each drop is the song's own shout, the breakdown is the turn
    (the bridge, or the last verse's closing line), the last build-up is the final hook, where the
    words have changed, and the outro is its last word. About 40 to 70 words: Anchit's favourites
    carry 27 and 57."""
    secs = sections(song.lyrics)
    verses = [lines for tag, lines in secs if _kind(tag).startswith("verse") and lines]
    hooks = [lines for tag, lines in secs if _kind(tag).startswith(("chorus", "hook", "final")) and lines]
    scene = (_first(secs, "intro") or (verses[0] if verses else []))[:1]
    hook = _hook_of(song, hooks[0] if hooks else [])
    last_hook = _hook_of(song, hooks[-1] if hooks else [])
    drop = next((ln for tag, lines in secs if _kind(tag).startswith("drop") for ln in lines), "")
    shout = chant(drop, 6) or f"{song.title}!"
    bridge = _first(secs, "bridge")
    turn = _budget(bridge, 24) if bridge else (verses[-1][-1:] if verses else [])
    outro_lines = _first(secs, "outro")
    outro = [ln for ln in outro_lines[-1:] if len(ln.split()) <= 5]
    if not outro and outro_lines:
        closing = chant(outro_lines[-1], 6)
        outro = [closing or song.title]
    def _render(h1: list[str], t_lines: list[str], h2: list[str]) -> str:
        parts = [("Intro", []), ("Verse", _bars(scene)), ("Build-Up", h1), ("Drop", [shout]),
                 ("Breakdown", _bars(t_lines)), ("Build-Up", h2), ("Drop", [shout]), ("Outro", outro)]
        return bare_tags("\n\n".join(f"[{tag}]\n" + "\n".join(lines) if lines else f"[{tag}]" for tag, lines in parts))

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


def club_vocals_line(song: Song, room: int = 44) -> str:
    """The caption's vocal layer for a club cut. Only who shouts (a man or a woman): the songbook's
    singer ("big female soul belter with a festival ...") was written for a sung song and was cut
    mid-phrase to fit, which sent broken words and the wrong kind of voice to the model."""
    who = "female" if re.search(r"\b(female|woman|women|girl|soprano|alto|contralto)\b", song.voice.lower()) else "male"
    if room < 36:
        return f"Vocals: {who} voice, natural English, every word clear, a chanted hook, drops instrumental"
    return (f"Vocals: {who} voice, natural English, every word clear, one line that sets the scene, a chanted hook, "
            "one line in the breakdown, long instrumental passages, intro and drops instrumental")


def sung_words(sheet: str) -> int:
    return sum(len(ln.split()) for ln in sheet.splitlines() if ln.strip() and not ln.strip().startswith("["))


RAP_LINE_SYLLABLES = 8       # one short line a bar: 4 to 5 syllables a second at 150 BPM
RAP_VERSE_LINES = 8          # an 8-bar verse


def _even_bars(ws: list[str], most: int) -> list[str]:
    """A long clause as bars of about equal length, each break before a joining word where one
    falls near and never after a dangling word. The old cut filled each bar to the brim and broke
    where it ran out: "with the sky / on my head than be found / in a house all alone"."""
    from .songbook import syllables
    total = syllables(" ".join(ws))
    cuts = [k for k in range(1, len(ws)) if ws[k - 1].strip(",").lower() not in DANGLING]
    good = [k for k in cuts if ws[k].lower() in BREAK_BEFORE]
    for n in range(max(2, -(-total // most)), len(ws) + 1):
        best, best_cost = None, None
        for pool, penalty in ((good, 0), (cuts, 3), (list(range(1, len(ws))), 6)):
            chosen, start = [], 0
            for part in range(1, n):
                want = total * part / n
                cand = [k for k in pool if k > start]
                if not cand:
                    chosen = None
                    break
                k = min(cand, key=lambda k: abs(syllables(" ".join(ws[:k])) - want))
                chosen.append(k)
                start = k
            if not chosen:
                continue
            edges = [0, *chosen, len(ws)]
            bars = [" ".join(ws[a:b]) for a, b in zip(edges, edges[1:])]
            lens = [syllables(x) for x in bars]
            longest, shortest = max(lens), min(lens)
            # avoid tiny 1-2 syllable trailing stubs ("turns poison / with age") when a balanced cut exists
            stub_penalty = 5 if total >= 6 and shortest < 3 else 0
            balance_cost = (longest - shortest) * 0.5
            cost = longest + penalty + stub_penalty + balance_cost
            if longest <= most + 2 and (best_cost is None or cost < best_cost):
                best, best_cost = bars, cost
        if best:
            return best
    return [" ".join(ws)]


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
        if syllables(piece) <= most + 2:       # a clause just over a bar stays whole
            out.append(piece)
        else:
            out += _even_bars(piece.split(), most)
    return [x.rstrip(",;:") for x in out]


def rap_cut(song: Song) -> str:
    """A rap song as short bars (Anchit, 2026-11-29: yes to "short lines of 6 to 8 syllables per
    bar"): every verse is its first eight short lines (an 8-bar verse), the hook four, and two drops
    that are music with one chant of at most six words, the second right before the outro (Anchit,
    2026-11-20: "songs like outrun your shadow with better drops")."""
    secs = sections(song.lyrics)
    drops = [lines for tag, lines in secs if _kind(tag).startswith("drop")]
    line = next((ln for d in drops for ln in d), "") or f"{song.title}!"
    shout = chant(line, 6) or f"{song.title}!"

    last_verse = next((tag for tag, lines in reversed(secs) if _kind(tag).startswith("verse") and lines), "")
    if sum(1 for tag, _ in secs if _kind(tag).startswith("verse")) < 2:
        last_verse = ""                        # a one-verse song opens, it does not close

    def cut(tag: str, lines: list[str]) -> list[str]:
        k = _kind(tag)
        if k.startswith("drop"):
            return [shout]
        most = 4 if k.startswith(("hook", "chorus", "final")) else 2 if k.startswith(("intro", "outro")) else RAP_VERSE_LINES
        if k.startswith("verse"):
            # two whole lines a verse, chosen for sense: both voices of an argument, the last verse's ending
            return _bars(story_lines(lines, 2, closing=tag == last_verse))
        if k.startswith(("hook", "chorus", "final")):
            # keep the lines that actually carry the song's title/hook (Model B choruses put the title late)
            lines = _hook_of(song, lines, 2)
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
