"""Hold alternate takes when a substantial part of the lyric sheet is reused."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache


@lru_cache(maxsize=1024)
def phrases(sheet: str) -> frozenset[tuple[str, ...]]:
    normalized = unicodedata.normalize("NFKC", sheet).casefold().replace("’", "'")
    normalized = re.sub(r"\[[^\]\n]*\]", " ", normalized)
    words = re.findall(r"[^\W_]+(?:'[^\W_]+)*", normalized)
    return frozenset(zip(words, words[1:], words[2:], words[3:], words[4:]))


def matching_lyrics(sheet: str | None, candidates, *, exclude_id: str | None = None) -> dict | None:
    """Compare consecutive five-word phrases, ignoring case, punctuation and section markers.

    Containment catches shortened versions. Minimum distinct evidence avoids blocking
    unrelated songs that share a short hook or a common phrase.
    """
    ours = phrases(sheet or "")
    if len(ours) < 16:
        return None
    for row in candidates:
        if exclude_id is not None and row.get("id") == exclude_id:
            continue
        theirs = phrases(row.get("lyrics_sung") or row.get("lyrics") or "")
        shorter = min(len(ours), len(theirs))
        if shorter >= 16 and len(ours & theirs) >= max(12, shorter * 0.60):
            return row
    return None


def review_held(profile, *titles: str | None) -> bool:
    from .suno import title_key

    holds = (profile.raw.get("queue") or {}).get("review_hold_titles") or []
    blocked = {title_key(title) for title in holds}
    return any(title_key(title) in blocked for title in titles if title)
