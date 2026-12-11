"""Remove genre and tempo labels from existing uploads in place, without changing their IDs or descriptions."""
from __future__ import annotations

import re
from pathlib import Path

from .config import CATALOG_PATH, Profile
from .ledger import clean_title
from .seo import MAX_TITLE, genre_free_title, youtube_title
from .util import log, read_json
from .youtube import YouTube

CHANNEL_PATH = CATALOG_PATH.parent / "channel.json"
GENRE_LINE = re.compile(r"^.+ · (\d+ BPM · )?[A-Z]+$")          # the old 'Genre · 154 BPM · ANCHOR' footer line
SEARCH_LINE = re.compile(r"^.+?(?: at \d+ BPM)?\. An [A-Z]+ original, free download below\.$")


def search_title(name: str, genre: str, bpm: int | None, artist: str) -> str:
    return youtube_title(name, artist=artist)


def search_line(genre: str, bpm: int | None, artist: str) -> str:
    return f"{genre}. An {artist} original, free download below."


def rewrite_description(text: str, genre: str, bpm: int | None, artist: str) -> str:
    """The search line first; the old footer genre line gone; everything else untouched."""
    lines = [l for l in text.split("\n") if not GENRE_LINE.match(l.strip())]
    if lines and SEARCH_LINE.match(lines[0].strip()):
        lines = lines[1:]
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return search_line(genre, bpm, artist) + ("\n\n" + body if body else "")


TEMPO_TITLE = re.compile(r"^(?P<name>.+?) \| (?P<genre>.+?) \d{2,3} BPM \| (?P<artist>.+)$")
TEMPO_WORDS = re.compile(r"\s*(?:[·|,-]\s*)?\b\d{2,3} BPM\b", re.I)


def strip_tempo(video: dict) -> tuple[str, str] | None:
    """For a video the records do not know (a hand upload, a full video made before the catalogue kept its id):
    take the tempo out of the words it already has. None when there is no tempo to take out."""
    m = TEMPO_TITLE.match(video["title"])
    title = genre_free_title(video["title"]) if m else genre_free_title(TEMPO_WORDS.sub("", video["title"]).strip())
    lines = [re.sub(r" at \d{2,3} BPM(?=\. An )", "", l) if SEARCH_LINE.match(l.strip()) else l
             for l in video["description"].split("\n")]
    desc = "\n".join(re.sub(r"( · )\d{2,3} BPM · ", r"\1", l) for l in lines)
    if title == video["title"] and desc == video["description"]:
        return None
    return title[:MAX_TITLE], desc


def facts(profile: Profile, video: dict, catalog: dict, channel: dict) -> tuple[str, str, int | None] | None:
    """(name, genre phrase, bpm) for a video, or None when nothing on record knows it."""
    known = channel.get("videos", {}).get(video["id"])
    if known:
        return clean_title(known["title"]), known["genre"], known.get("bpm")
    by_url = {}
    for d in catalog.get("drops", []):
        for k in ("youtube_url", "youtube_short_url", "youtube_full_url"):
            u = d.get(k) or ""
            vid = u.rsplit("=", 1)[-1].rsplit("/", 1)[-1] if u else None
            if vid:
                by_url[vid] = d
    d = by_url.get(video["id"])
    if not d:
        return None
    lane = next((l for l in profile.lanes if l.id == d.get("lane")), None)
    genre = lane.genre_line.split(",")[0].strip() if lane else (d.get("lane_name") or "Hard Techno")
    return clean_title(d["title"]), genre, int(d["bpm"]) if d.get("bpm") else None


def run(profile: Profile, *, catalog_path: Path = CATALOG_PATH, channel_path: Path = CHANNEL_PATH,
        api: YouTube | None = None, dry_run: bool = False, max_updates: int = 150) -> dict:
    """Retitle the complete channel in quota-bounded batches; never rewrite genre descriptions."""
    from .youtube import YouTubeError
    api = api or YouTube()
    catalog = read_json(catalog_path, {}) or {}
    channel = read_json(channel_path, {}) or {}
    artist = profile.artist["name"]
    videos = api.channel_videos(profile.artist["youtube_channel_id"])
    changed, same, unknown, remaining = [], [], [], []
    quota_exhausted = False
    for v in videos:
        f = facts(profile, v, catalog, channel)
        original = v["title"]
        # Preserve lyric/official video and remix qualifiers; do not guess a genre.
        title = genre_free_title(original)
        if f and title == original and " | " not in original:
            name = f[0]
            if original.casefold() == name.casefold():
                title = youtube_title(name, artist=artist)
        if title == original:
            (same if f else unknown).append(v["id"])
            continue
        if len(changed) >= max_updates or quota_exhausted:
            remaining.append(v["id"])
            continue
        if not dry_run:
            try:
                api.update_video(v, title=title, description=v["description"])
            except YouTubeError as exc:
                if "quotaExceeded" not in str(exc) and "dailyLimitExceeded" not in str(exc):
                    raise
                quota_exhausted = True
                remaining.append(v["id"])
                continue
        changed.append({"id": v["id"], "from": original, "to": title})
    log(f"retitle: {len(changed)} updated, {len(same)} already right, {len(unknown)} unchanged unclassified, {len(remaining)} remaining")
    return {"changed": changed, "same": same, "unknown": unknown, "remaining": remaining,
            "quota_exhausted": quota_exhausted, "scanned": len(videos)}
