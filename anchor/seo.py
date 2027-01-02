"""Titles, descriptions and tags that a search can find.

Measured on 2026-09-20 with vidIQ on this channel: the bare title "Pressure Spiral" scored
67/100, "Pressure Spiral - Acid Industrial Techno, 154 BPM | ANCHOR" scored 72. Keyword
demand the same day: "industrial techno" 105k searches/month at competition 18.5 (the
channel's exact lane, and the lowest competition of anything related), "berlin techno" up
54% in 30 days, "peak time techno" up 68%, "hard techno" 318k/month at competition 37.
Titles now contain only the song name and artist; descriptions carry genre in the first
two lines (the part YouTube shows before "more"), and the hashtags are the three phrases
with the best demand-to-competition ratio.

The title itself comes from the song when the song has one: the most repeated sung line,
if it is a usable phrase, beats a name the generator drew from a word list ("Welcome to
Project Mayhem" x6 is why that track is called Project Mayhem).
"""
from __future__ import annotations

from datetime import datetime, timezone

import collections
import re

from .config import Lane, Profile

STOP = {"yeah", "woo", "oh", "ah", "hey", "la", "na", "the", "and", "you", "i", "it", "to", "a"}
MAX_TITLE = 100


def _norm(line: str) -> str:
    return re.sub(r"[^a-z' ]", "", line.lower()).strip()


LEAD_INS = ("welcome to the", "welcome to", "this is the beat we are", "this is the beat", "this is the",
            "this is", "we are the", "we are", "i said", "i'll", "i will", "it's", "its", "and the", "and",
            "feel the", "we're")
REJECT = {"i said", "you know", "come on", "let's go"}   # sung a lot, says nothing
FILLER = {"yeah", "woo", "oh", "ah", "hey", "la", "na", "uh", "ooh"}


def _clean(hook: str) -> str:
    changed = True
    while changed:
        changed = False
        for lead in LEAD_INS:
            if hook.startswith(lead + " ") and len(hook.split()) - len(lead.split()) >= 2:
                hook = hook[len(lead) + 1:]
                changed = True
    return hook


def hook_title(lyrics: str | None, min_repeats: int = 2, max_words: int = 10) -> str | None:
    """The line the song repeats most, title-cased, or None if nothing qualifies.

    A qualifying hook is sung at least twice and, once its lead-in is stripped ("welcome to",
    "this is the beat we are"), is two to five real words that are not filler shouts.
    "Push it past the limit" qualifies; "Woo" and "I said" do not.
    """
    if not lyrics:
        return None
    counts: collections.Counter = collections.Counter()
    for raw in lyrics.splitlines():
        raw = re.sub(r"\[.*?\]", "", raw)                 # section tags are not lyrics
        for part in re.split(r"[,;.!?]+", raw):
            words = [w for w in _norm(part).split() if w]
            if 2 <= len(words) <= max_words:
                counts[" ".join(words)] += 1
    for hook, c in counts.most_common():
        if c < min_repeats:
            break
        hook = _clean(hook)
        words = hook.split()
        if hook in REJECT or not (2 <= len(words) <= 5) or all(w in STOP | FILLER for w in words):
            continue
        return " ".join(w.capitalize() if i == 0 or w not in {"of", "the", "a", "to", "in", "and"} else w
                        for i, w in enumerate(words))
    return None


def genre_phrase(lane: Lane) -> str:
    """The first phrase of the lane's genre line, Title Case: 'Acid Industrial Techno'."""
    return lane.genre_line.split(",")[0].strip()


# Strip metadata segments, not words in the actual song name.
_GENRE_SUFFIX = re.compile(
    r"\b(?:techno|trance|house|hardstyle|rawstyle|hardcore|hard\s*tech|hip[ -]?hop|rap|"
    r"psytrance|dubstep|drum\s*(?:and|&|n)\s*bass|dnb|edm|electronic|rave|acid|"
    r"industrial|psychedelic|pop|rock|ambient|dance|trap|breakbeat)\b", re.I)
_TEMPO_SUFFIX = re.compile(r"\b\d{2,3}\s*BPM\b", re.I)


def genre_free_title(title: str) -> str:
    """Remove appended genre/tempo labels from old or externally supplied track titles.

    Preserve the song name, artist, version and official/lyric video qualifiers.
    A genre word in the actual song name (e.g. Acid Rain) is not a metadata label.
    """
    parts = [p.strip() for p in re.split(r"\s*\|\s*", title or "") if p.strip()]
    if not parts:
        return ""
    head = parts[0]
    # Older search titles used a spaced dash before the genre.
    dash = re.split(r"\s+[-–—]\s+", head)
    if len(dash) > 1 and (_GENRE_SUFFIX.search(dash[-1]) or _TEMPO_SUFFIX.search(dash[-1])):
        head = " - ".join(dash[:-1])
    # Preserve a leading artist credit, stripping only explicitly separated metadata.
    rest = []
    for part in parts[1:]:
        if _GENRE_SUFFIX.search(part) or _TEMPO_SUFFIX.search(part):
            continue
        rest.append(part)
    return " | ".join([head, *rest])[:MAX_TITLE]


def youtube_title(title: str, lane: Lane | None = None, bpm: int | None = None, artist: str | None = None) -> str:
    """Song name and artist only. Genre and tempo never belong in the title."""
    name = genre_free_title(title)
    if artist and not name.casefold().endswith(" | " + artist.casefold()):
        out = f"{name} | {artist}"
        return out if len(out) <= MAX_TITLE else name[:MAX_TITLE]
    return name[:MAX_TITLE]


_LISTENING_CONTEXT = {
    "hardtech": "Built for late-night drives, heavy gym sets, and deep focus.",
    "psy": "Built for late-night sessions, long drives, and deep focus.",
    "rap": "Built for late-night focus, workouts, and high-output sessions.",
    "hiphop": "Built for late-night drives, deep work, and quiet momentum.",
}


def tags(profile: Profile, lane: Lane, bpm: int) -> list[str]:
    """Search tags follow the actual lane; never append techno tags to rap or hip-hop."""
    yt = profile.youtube
    group = lane.group or "hardtech"
    specific = (yt.get("tags_by_group") or {}).get(group, [])
    year = datetime.now(timezone.utc).year
    genre = genre_phrase(lane).lower()
    return list(dict.fromkeys([*lane.tags, *specific, *yt.get("base_tags", []),
                               genre, f"{int(bpm)} bpm", f"{int(bpm)} bpm {genre}", f"{genre} {year}", "ANCHOR music"]))


def vibe_copy(brief: dict) -> str:
    """Two short lines about the record, in the house voice: what it does, not its specs.

    The mood arc is already written as a sentence in the profile ("tense and coiled, exploding
    at the first drop, never letting go"); the special moment is the one detail worth a line.
    A queued track with hand-written copy (``brief['vibe']``) keeps it.
    """
    if brief.get("vibe"):
        return brief["vibe"]
    mood = (brief.get("mood") or "").strip().rstrip(".")
    special = (brief.get("special") or "").strip().rstrip(".")
    lines = []
    if mood:
        lines.append(mood[0].upper() + mood[1:] + ".")
    if special:
        lines.append(special[0].upper() + special[1:] + ".")
    return "\n\n".join(lines) if lines else f"{brief['title']}. Nothing soft in it."


def preview_copy(body: str, limit: int = 140) -> str:
    """The Short's words: the first sentence of the copy, plus the second when both fit a
    phone's two lines. A Short is the preview, so it says less than the full track."""
    sentences = [s for s in re.split(r"(?<=[.?])\s+", " ".join(body.split())) if s]
    if not sentences:
        return body
    two = " ".join(sentences[:2])
    return two if len(two) <= limit else sentences[0]


_BEST_FOR = {
    "hardtech": "Late-night drives, heavy gym sets, deep focus",
    "psy": "Late-night sessions, long drives, deep focus",
    "rap": "Workouts, deep focus, high-output sprints",
    "hiphop": "Late-night drives, deep work, quiet momentum",
}

_COMMENT_PROMPTS = (
    "Headphones or speakers — where are you playing {title}?",
    "Built {title} to hit straight out of the gate. Did the first drop or the back half land harder?",
    "Playing {title} for late-night focus, a night drive, or the gym?",
    "Drop the timestamp where {title} hits hardest for you.",
    "Rate the groove on {title} from 1 to 10 — should the next ANCHOR release go darker or faster?",
)


def engagement_comment(brief: dict, lane: Lane | None = None) -> str:
    """Deterministic, natural top-level question to spark early comments on each upload."""
    title = genre_free_title(str(brief.get("title") or "this one")) or "this one"
    idx = sum(ord(ch) for ch in title) % len(_COMMENT_PROMPTS)
    return _COMMENT_PROMPTS[idx].format(title=title)


def _fmt_ts(sec: float) -> str:
    s = max(0, int(round(sec)))
    return f"{s // 60}:{s % 60:02d}"


def _sec(item: object, key: str) -> float | None:
    if isinstance(item, dict):
        val = item.get(key)
        return float(val) if isinstance(val, (int, float)) else None
    return float(item) if isinstance(item, (int, float)) else None


def chapters_block(brief: dict) -> str:
    """YouTube timeline chapters for 4+ minute uploads when arc timings are available."""
    if float(brief.get("duration_s") or 0) < 240:
        return ""
    arc = brief.get("arc") or {}
    drops = sorted(t for x in (arc.get("drops") or []) if (t := _sec(x, "at")) is not None and t >= 20)
    breaks = sorted(t for x in (arc.get("breakdowns") or []) if (t := _sec(x, "start")) is not None and t >= 25)
    points: list[tuple[float, str]] = [(0.0, "Intro")]
    if drops:
        points.append((drops[0], "Main Drop"))
    if breaks and (not drops or breaks[0] > drops[0] + 15):
        points.append((breaks[0], "Breakdown"))
    if len(drops) > 1 and drops[-1] > points[-1][0] + 15:
        points.append((drops[-1], "Final Release"))
    if len(points) < 3:
        return ""
    points.sort(key=lambda item: item[0])
    return "\n".join(f"{_fmt_ts(t)} {label}" for t, label in points)


def description(profile: Profile, brief: dict, platform: str = "youtube") -> str:
    """Direct, humanized description built for YouTube Search (SEO) and answer engines (AEO):
    genre lead line, track story/vibe, structured AEO block, binge-session links, copyright,
    and strictly 3-4 specific hashtags.

    ``platform``: ``youtube`` (the full track), ``short`` (the 24 s drop hook: shorter copy, a
    pointer to the full track, #shorts) or ``instagram`` (the Reel caption)."""
    yt, name = profile.youtube, profile.artist["name"]
    lane = profile.lane(brief["lane"])
    site = profile.artist["site_url"].removeprefix("https://").rstrip("/")
    playlist = yt.get("playlist_url", "")
    mix_url = yt.get("mix_url", "")
    copy = brief.get("copy") or {}
    body = copy.get("body") or vibe_copy(brief)
    year = (brief.get("date") or datetime.now(timezone.utc).date().isoformat())[:4]
    rights = f"© {year} {name}"
    group = lane.group or "hardtech"
    genre = genre_phrase(lane)
    best_for = _BEST_FOR.get(group, "Late-night drives, deep focus, gym sets")
    aeo = f"Sound: {genre}\nBest for: {best_for}\nProject: {name}"
    line = f"{genre}. An {name} original, free download below."
    idea = (brief.get("theme_idea") or "").strip()
    if idea:
        idea_clean = idea[0].upper() + idea[1:] if len(idea) > 1 else idea.upper()
        body = f"The story: {idea_clean.rstrip('.')}.\n\n{body}"
    handle = profile.artist.get("instagram_handle")
    free = f"Free download: {site}" + (f" | IG @{handle.lstrip('@')}" if handle else "")
    group_hashtags = (yt.get("hashtags_by_group") or {}).get(group, yt.get("hashtags", []))
    if platform == "instagram":
        insta = (yt.get("instagram_hashtags_by_group") or {}).get(group, yt.get("instagram_hashtags", []))
        tags = " ".join(tag for tag in dict.fromkeys([*group_hashtags, *insta]) if "playlist" not in tag.casefold())
        ig_cta = f"Save this for your next session and follow @{handle.lstrip('@')} for new drops." if handle else "Save this for your next session."
        caption = "\n".join([line, "", body, "", aeo, ig_cta, free, rights, "", tags])
        return re.sub(r"\bplaylist\b", "catalogue", caption, flags=re.IGNORECASE)
    links = [f"All tracks: {playlist}" if playlist else f"Full catalogue: {site}", free]
    if mix_url and platform == "youtube":
        links.insert(0, f"Full mix: {mix_url}")
    if platform == "short":
        full = brief.get("full_video_url") or (profile.artist.get("youtube_url", "").rstrip("/") + "/videos")
        links = [f"Full track: {full}", *links]
        tags = " ".join(dict.fromkeys([*group_hashtags[:2], "#anchormusic", "#shorts"]))
        short_cta = "Follow @AT_ANCHOR for more underground cuts. Full track linked above."
        return "\n".join([line, "", preview_copy(body), "", *links, aeo, short_cta, rights, "", tags])
    chapters = chapters_block(brief)
    parts = [line, "", body]
    if chapters:
        parts += ["", chapters]
    tags = copy.get("hashtags") or " ".join(group_hashtags)
    parts += ["", *links, aeo, rights, "", tags]
    return "\n".join(parts)
