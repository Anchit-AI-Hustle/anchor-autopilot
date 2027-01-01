"""Repair missing YouTube Shorts and full videos without regenerating existing songs.

Shorts prefer Buffer (no YouTube upload quota). If Buffer rejects a Short, the YouTube
Data API is the fallback when quota remains. Full videos use the YouTube Data API.
Every result is written back to the canonical catalogue and can be retried on the next run.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from anchor import catalog, dupes, quota, seo
from anchor.config import CATALOG_PATH, load_profile, env
from anchor.pipeline import catalog_release_blockers
from anchor.publish import Buffer, BufferError, verify_media_url
from anchor.util import iso, read_json, utcnow, write_json
from anchor.youtube import YouTube, configured as youtube_configured, playlist_id as youtube_playlist_id


def now_iso() -> str:
    return iso(utcnow())


def quota_budget(profile) -> int:
    return int(profile.youtube.get("daily_quota_budget", 8000))


def brief_for(profile, drop: dict) -> tuple[object, dict]:
    lane = profile.lane(drop.get("lane") or "hardtech")
    brief = {
        "id": drop.get("id"), "date": drop.get("date"), "title": drop.get("title"),
        "lane": lane.id, "lane_name": lane.name, "genre_group": lane.group,
        "bpm": int(drop.get("bpm") or 150), "key": drop.get("key") or "",
        "theme_name": drop.get("theme_name") or "", "theme_idea": drop.get("theme_idea") or "",
        "genre_line": drop.get("genre_line") or lane.genre_line,
        "style_line": drop.get("style_line") or lane.style_line,
        "caption": drop.get("caption") or "", "mood": drop.get("mood") or "",
        "special": drop.get("hook") or drop.get("theme_idea") or "",
        "full_video_url": drop.get("youtube_full_url") or drop.get("youtube_url") or "",
        "copy": {"body": drop.get("description") or drop.get("vibe") or
                 drop.get("theme_idea") or drop.get("style_line") or ""},
    }
    return lane, brief


def media_download(url: str, dst: Path) -> Path:
    request = urllib.request.Request(url, headers={"User-Agent": "anchor-autopilot/1.0"})
    with urllib.request.urlopen(request, timeout=90) as response, dst.open("wb") as output:
        shutil.copyfileobj(response, output)
    if not dst.exists() or dst.stat().st_size < 100_000:
        raise RuntimeError(f"downloaded media is missing or too small: {url}")
    return dst


def quota_spend(cat: dict, now: datetime) -> int:
    uploads = read_json(ROOT / "site" / "data" / "uploads.json", {}) or {}
    return quota.used([*cat.get("drops", []), *quota.from_uploads(uploads)], now)


def persist(cat: dict, drop: dict) -> None:
    catalog.upsert(cat, drop)
    catalog.save(cat, CATALOG_PATH)


def delivery_record(drop: dict) -> dict:
    record = drop.get("youtube_delivery") or {}
    if not isinstance(record, dict):
        record = {}
    return record


def set_short_state(drop: dict, *, status: str, post_id: str | None = None,
                    url: str | None = None, error: str | None = None, via: str = "buffer") -> None:
    drop["short_status"] = status
    drop["short_checked_at"] = now_iso()
    drop["short_error"] = error
    drop["short_buffer_failed"] = bool(error and via == "buffer")
    if post_id:
        drop["buffer_short_post_id"] = post_id if via == "buffer" else drop.get("buffer_short_post_id")
    if url:
        drop["youtube_short_url"] = url
    drop["short_via"] = via
    delivery = delivery_record(drop)
    delivery["youtube_short"] = {
        "post_id": post_id or drop.get("buffer_short_post_id"),
        "status": status, "external_link": url, "error": error, "via": via,
    }
    drop["youtube_delivery"] = delivery
    if via == "youtube_api":
        drop["delivery_backfill_at"] = now_iso()


def find_existing(api, videos: list[dict], title: str, cat: dict, *, short: bool) -> str | None:
    if api is None or not videos:
        return None
    video_id = dupes.is_reupload(title, videos, catalog=cat, short=short)
    return f"https://youtu.be/{video_id}" if video_id else None


def post_state(post: dict) -> tuple[str, str | None, str | None]:
    status = str(post.get("status") or "pending").lower()
    external = post.get("externalLink") or post.get("external_link")
    error = post.get("error")
    if isinstance(error, dict):
        error = error.get("message") or json.dumps(error, ensure_ascii=False)
    return status, external, str(error) if error else None


def held_back(drop: dict) -> bool:
    """A song its own checks refused is never delivered by a repair (2026-12-23)."""
    return drop.get("status") in ("held", "rejected") or drop.get("status") == "made" and bool(catalog_release_blockers(drop))


def backfill_shorts(profile, cat: dict, *, maximum: int, buffer: Buffer | None,
                    channel: dict | None, api: YouTube | None, videos: list[dict],
                    now: datetime) -> dict:
    summary = {"checked": 0, "created": 0, "recovered": 0, "pending": 0, "failed": 0}
    candidates = sorted(
        (d for d in cat.get("drops", []) if d.get("video_url") and not d.get("youtube_short_url") and not held_back(d)),
        key=lambda d: (d.get("date") or "", d.get("id") or ""),
    )
    for drop in candidates:
        if summary["created"] >= maximum:
            break
        summary["checked"] += 1
        lane, brief = brief_for(profile, drop)
        title = seo.youtube_title(drop["title"], lane, brief["bpm"], profile.artist["name"])
        existing = find_existing(api, videos, title, cat, short=True)
        if existing:
            set_short_state(drop, status="sent", url=existing, via="existing")
            drop["short_buffer_failed"] = False
            persist(cat, drop)
            summary["recovered"] += 1
            continue

        post_id = drop.get("buffer_short_post_id")
        retry_count = int(drop.get("short_retry_count") or 0)
        if post_id and buffer is not None:
            try:
                post = buffer.post(post_id)
                status, external, error = post_state(post)
                set_short_state(drop, status=status, post_id=post_id, url=external, error=error, via="buffer")
                persist(cat, drop)
                if external:
                    summary["recovered"] += 1
                    continue
                if status not in ("error", "failed", "rejected", "removed"):
                    summary["pending"] += 1
                    continue
            except Exception as exc:
                drop["short_error"] = f"Buffer status check: {type(exc).__name__}: {exc}"[:600]
                drop["short_checked_at"] = now_iso()
                persist(cat, drop)
                summary["failed"] += 1
                continue

        if retry_count >= 3:
            drop["short_status"] = "error"
            drop["short_error"] = drop.get("short_error") or "retry limit reached (3)"
            persist(cat, drop)
            summary["failed"] += 1
            continue

        if buffer is not None and channel is not None:
            try:
                media = verify_media_url(drop["video_url"], attempts=2, wait_s=2)
                description = seo.description(profile, brief, "short")
                post = buffer.create_short(
                    channel["id"], title=title, description=description, video_url=media["url"],
                    due_at=None, category_id=str(profile.youtube.get("category_id", "10")),
                    privacy=str(profile.youtube.get("privacy", "public")),
                    ai_generated=bool(profile.youtube.get("ai_generated", True)), notify=False,
                )
                post_id = str(post["id"])
                retry_count += 1
                drop["short_retry_count"] = retry_count
                drop["short_via"] = "buffer"
                drop["short_buffer_failed"] = False
                drop["short_error"] = None
                try:
                    latest = buffer.post(post_id)
                    status, external, error = post_state(latest)
                except Exception:
                    status, external, error = str(post.get("status") or "scheduled").lower(), post.get("externalLink"), None
                set_short_state(drop, status=status, post_id=post_id, url=external, error=error, via="buffer")
                drop["short_retry_count"] = retry_count
                persist(cat, drop)
                summary["created"] += 1
                if external:
                    summary["recovered"] += 1
                else:
                    summary["pending"] += 1
                continue
            except Exception as exc:
                retry_count += 1
                drop["short_retry_count"] = retry_count
                drop["short_status"] = "error"
                drop["short_error"] = f"Buffer create failed: {type(exc).__name__}: {exc}"[:600]
                drop["short_buffer_failed"] = True
                drop["short_checked_at"] = now_iso()
                persist(cat, drop)

        # Buffer is unavailable or rejected the media: use the official API only when budget remains.
        if api is not None:
            budget = quota_budget(profile)
            spend = quota_spend(cat, now)
            if spend + quota.COST_BUFFER_SHORT <= budget:
                try:
                    with tempfile.TemporaryDirectory(prefix="anchor-short-") as tmp:
                        path = media_download(drop["video_url"], Path(tmp) / "short.mp4")
                        result = api.upload(
                            path, title=title, description=seo.description(profile, brief, "short"),
                            tags=seo.tags(profile, lane, brief["bpm"]),
                            category_id=str(profile.youtube.get("category_id", "10")),
                            privacy=str(profile.youtube.get("privacy", "public")),
                            ai_generated=bool(profile.youtube.get("ai_generated", True)), notify=False,
                        )
                    video_id = str(result.get("id") or "")
                    if not video_id:
                        raise RuntimeError(f"YouTube API returned no video id: {result}")
                    url = result.get("url") or f"https://youtu.be/{video_id}"
                    set_short_state(drop, status=str(result.get("status") or "public").lower(),
                                    post_id=video_id, url=url, via="youtube_api")
                    drop["short_buffer_failed"] = True
                    drop["short_error"] = None
                    persist(cat, drop)
                    summary["created"] += 1
                except Exception as exc:
                    drop["short_status"] = "error"
                    drop["short_error"] = f"YouTube API fallback failed: {type(exc).__name__}: {exc}"[:600]
                    drop["short_checked_at"] = now_iso()
                    persist(cat, drop)
                    summary["failed"] += 1
            else:
                drop["short_status"] = "error"
                drop["short_error"] = f"YouTube quota guard: {spend}+{quota.COST_BUFFER_SHORT}>{budget}"
                drop["short_checked_at"] = now_iso()
                persist(cat, drop)
                summary["failed"] += 1
        else:
            summary["failed"] += 1
    return summary


def backfill_full(profile, cat: dict, *, maximum: int, api: YouTube | None,
                  videos: list[dict], now: datetime) -> dict:
    summary = {"checked": 0, "uploaded": 0, "recovered": 0, "failed": 0, "skipped_quota": 0}
    if maximum <= 0 or api is None:
        return summary
    candidates = sorted(
        (d for d in cat.get("drops", []) if d.get("full_video_url") and not d.get("youtube_full_url") and not held_back(d) and
         not (d.get("video_url") and d.get("youtube_url"))),
        key=lambda d: (d.get("date") or "", d.get("id") or ""),
    )
    for drop in candidates:
        if summary["uploaded"] >= maximum:
            break
        summary["checked"] += 1
        lane, brief = brief_for(profile, drop)
        title = seo.youtube_title(drop["title"], lane, brief["bpm"], profile.artist["name"])
        existing = find_existing(api, videos, title, cat, short=False)
        if existing:
            drop["youtube_full_url"] = existing
            drop["youtube_url"] = existing
            drop["youtube_via"] = "existing"
            drop["full_backfill_via"] = "existing"
            drop["full_status"] = "sent"
            drop["full_error"] = None
            drop["full_checked_at"] = now_iso()
            delivery = delivery_record(drop)
            delivery["youtube"] = {"post_id": existing.rsplit("/", 1)[-1], "status": "public",
                                   "external_link": existing, "via": "existing"}
            drop["youtube_delivery"] = delivery
            persist(cat, drop)
            summary["recovered"] += 1
            continue

        spend = quota_spend(cat, now)
        if spend + quota.COST_BUFFER_SHORT > quota_budget(profile):
            summary["skipped_quota"] += 1
            continue
        try:
            with tempfile.TemporaryDirectory(prefix="anchor-full-") as tmp:
                path = media_download(drop["full_video_url"], Path(tmp) / "full.mp4")
                result = api.upload(
                    path, title=title, description=seo.description(profile, brief, "youtube"),
                    tags=seo.tags(profile, lane, brief["bpm"]),
                    category_id=str(profile.youtube.get("category_id", "10")),
                    privacy=str(profile.youtube.get("privacy", "public")),
                    ai_generated=bool(profile.youtube.get("ai_generated", True)), notify=False,
                )
            video_id = str(result.get("id") or "")
            if not video_id:
                raise RuntimeError(f"YouTube API returned no video id: {result}")
            url = result.get("url") or f"https://youtu.be/{video_id}"
            cover = ROOT / "site" / str(drop.get("cover") or "")
            if cover.is_file():
                try:
                    api.set_thumbnail(video_id, cover)
                except Exception:
                    pass
            playlist = youtube_playlist_id(profile.youtube.get("playlist_url")) or profile.youtube.get("playlist_id")
            if playlist:
                try:
                    api.add_to_playlist(video_id, str(playlist))
                except Exception:
                    pass
            drop["youtube_full_url"] = url
            drop["youtube_url"] = url
            drop["youtube_via"] = "youtube_api"
            drop["full_backfill_via"] = "youtube_api"
            drop["full_status"] = str(result.get("status") or "public").lower()
            drop["full_error"] = None
            drop["full_checked_at"] = now_iso()
            drop["delivery_backfill_at"] = now_iso()
            delivery = delivery_record(drop)
            delivery["youtube"] = {"post_id": video_id, "status": drop["full_status"],
                                   "external_link": url, "via": "youtube_api"}
            drop["youtube_delivery"] = delivery
            persist(cat, drop)
            summary["uploaded"] += 1
        except Exception as exc:
            drop["full_status"] = "error"
            drop["full_error"] = f"{type(exc).__name__}: {exc}"[:600]
            drop["full_checked_at"] = now_iso()
            persist(cat, drop)
            summary["failed"] += 1
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Repair missing ANCHOR YouTube full videos and Shorts")
    parser.add_argument("--max-shorts", type=int, default=4)
    parser.add_argument("--max-full", type=int, default=1)
    args = parser.parse_args()

    profile = load_profile()
    cat = catalog.load(CATALOG_PATH, profile)
    buffer = None
    channel = None
    buffer_key = env("BUFFER_API_KEY", "")
    youtube_channel_id = profile.artist["youtube_channel_id"]
    if buffer_key:
        try:
            buffer = Buffer(buffer_key)
            channel = buffer.youtube_channel(youtube_channel_id, env("BUFFER_CHANNEL_ID", ""))
        except Exception as exc:
            print(f"Buffer unavailable: {type(exc).__name__}: {exc}", file=sys.stderr)

    api = None
    videos: list[dict] = []
    if youtube_configured():
        try:
            api = YouTube()
            videos = api.channel_videos(youtube_channel_id)
        except Exception as exc:
            print(f"YouTube API unavailable: {type(exc).__name__}: {exc}", file=sys.stderr)
            api = None

    now = utcnow()
    short_result = backfill_shorts(profile, cat, maximum=max(0, args.max_shorts),
                                   buffer=buffer, channel=channel, api=api, videos=videos, now=now)
    full_result = backfill_full(profile, cat, maximum=max(0, args.max_full),
                                api=api, videos=videos, now=now)
    catalog.save(cat, CATALOG_PATH)
    result = {"finished_at": now_iso(), "shorts": short_result, "full": full_result,
              "buffer_available": buffer is not None, "youtube_api_available": api is not None}
    catalog.update_status(ROOT / "site" / "data" / "status.json", last_delivery_backfill=result)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
