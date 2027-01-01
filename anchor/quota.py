"""How many songs a day the channel can take (Anchit, 2026-10-24: "max possible", not two).

The ceiling is YouTube's, not ours: the Data API gives a project 10,000 units a day, reset at
midnight Pacific time, and an upload costs 1,600 (thumbnail and playlist ~100 more). A song
whose full video AND Short go up through the API costs ~3,300; with the Short sent through
Buffer (which posts to YouTube without touching our API quota) it costs ~1,700.

So every run makes the day's next missing song (YYYY-MM-DD, then -2, -3 ...) only while the
Pacific day's estimated spend plus the next song stays inside the budget. When Buffer works
that is five songs a day; when it does not, the estimate rises to the API cost and the channel
falls back to two, never to a half-posted song with its Short refused for quota.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")
UPLOAD = 1600          # videos.insert
EXTRAS = 100           # thumbnails.set + playlistItems.insert
COST_API_SHORT = 2 * UPLOAD + EXTRAS      # full video and Short through the API
COST_BUFFER_SHORT = UPLOAD + EXTRAS       # full video through the API, Short through Buffer


def day_start(now: datetime) -> datetime:
    """Start of the YouTube quota day (midnight Pacific) that ``now`` falls in, in UTC."""
    local = now.astimezone(PACIFIC)
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def seconds_until_reset(now: datetime) -> int:
    """Time until the next Pacific midnight, with a five-minute reset buffer."""
    local = now.astimezone(PACIFIC)
    reset = local.replace(hour=0, minute=5, second=0, microsecond=0)
    if local >= reset:
        reset += timedelta(days=1)
    return int((reset.astimezone(timezone.utc) - now).total_seconds())


def cost(drop: dict) -> int:
    """Estimated API units a published drop used."""
    delivery = drop.get("youtube_delivery")
    if delivery is not None:
        full = delivery.get("youtube") or {}
        short = delivery.get("youtube_short") or {}
        full_cost = COST_BUFFER_SHORT if full.get("via") == "youtube_api" and full.get("post_id") else 0
        short_cost = UPLOAD if short.get("via") == "youtube_api" and short.get("post_id") else 0
        return full_cost + short_cost
    if drop.get("youtube_via") != "youtube_api":
        return 0                                  # Buffer-only drops never touch the API
    return COST_BUFFER_SHORT if drop.get("short_via") == "buffer" else COST_API_SHORT


def _parse(raw: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat((raw or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def _when(drop: dict) -> datetime | None:
    """When the drop spent quota: when it went up (post_at), not when it was rendered. 2026-11-10:
    three songs rendered before the Pacific midnight and uploaded after it counted on the day
    before, the check said 0 units used and the playlist sync then hit quotaExceeded."""
    return _parse(drop.get("delivery_backfill_at")) or _parse(drop.get("post_at")) or _parse(drop.get("created_at"))


def from_uploads(uploads: dict | None) -> list[dict]:
    """The one-off uploads (site/data/uploads.json: lyric re-cuts, motion videos) as spend rows:
    each is a full video through the API."""
    return [{"youtube_via": "youtube_api", "short_via": "buffer", "post_at": e["uploaded_at"]}
            for e in (uploads or {}).get("uploads", []) if e.get("uploaded_at") and e.get("youtube_url")]


def used(drops: list[dict], now: datetime) -> int:
    start = day_start(now)
    end = now + timedelta(hours=1)
    total = 0
    for d in drops:
        backfill = _parse(d.get("delivery_backfill_at"))
        orig = _parse(d.get("post_at")) or _parse(d.get("created_at"))
        if backfill and orig and orig < start:
            # Old drop backfilled today: charge only what was backfilled today, never
            # re-charging the original full video from an earlier quota day.
            w = now if backfill > now else backfill
            if start <= w <= end:
                full_today = d.get("full_backfill_via") == "youtube_api"
                short_today = d.get("short_via") == "youtube_api" and not full_today
                total += (COST_BUFFER_SHORT if full_today else 0) + (UPLOAD if short_today else 0)
            continue
        w = backfill or orig
        if w and w > now:            # scheduled to go public later: it was uploaded already
            w = now
        if w and start <= w <= end:
            total += cost(d)
    return total


def next_cost(drops: list[dict], shorts_via_buffer: bool = True) -> int:
    """What the next song is expected to cost: the Buffer price while Shorts are set to go
    through Buffer and the last attempt did not fail; the full API price otherwise."""
    if not shorts_via_buffer:
        return COST_API_SHORT
    api = [d for d in drops if d.get("youtube_via") == "youtube_api" and _when(d)]
    if api and max(api, key=_when).get("short_buffer_failed"):
        return COST_API_SHORT
    return COST_BUFFER_SHORT


def drop_complete(drop: dict) -> bool:
    """A new-format release is complete only when both full video and Short are delivered or queued."""
    # Older catalogue entries predate separate full/Short fields; retain their historical state.
    if not drop.get("video_url") and not drop.get("youtube_delivery"):
        return drop.get("status") not in ("dry-run", "error", "planned")
    delivery = drop.get("youtube_delivery") or {}
    full = delivery.get("youtube") or {}
    short = delivery.get("youtube_short") or {}
    full_status = str(drop.get("status") or full.get("status") or "").lower()
    short_status = str(drop.get("short_status") or short.get("status") or "").lower()
    full_ok = bool(drop.get("youtube_full_url") or drop.get("youtube_url") or full.get("external_link") or
                   (full.get("post_id") and full_status in ("scheduled", "pending", "processing", "sent", "public")))
    short_ok = bool(drop.get("youtube_short_url") or short.get("external_link") or
                    ((drop.get("buffer_short_post_id") or short.get("post_id")) and
                     short_status in ("scheduled", "pending", "processing", "sent", "public")))
    failed = any(str(drop.get(k) or "").lower() in ("error", "failed", "removed")
                 for k in ("status", "short_status"))
    failed = failed or bool(full.get("error")) or bool(short.get("error"))
    return full_ok and short_ok and not failed


def next_drop(drops: list[dict], day: str, slots: int, budget: int, now: datetime,
              shorts_via_buffer: bool = True) -> tuple[str | None, str]:
    """The drop id the next run should make for ``day``, or None and why not."""
    # Existing rendered artifacts are repaired in place; never regenerate a second song for the slot.
    done = {d.get("id") for d in drops if drop_complete(d) or d.get("status") in ("held", "rejected")
            or (d.get("audio_url") and d.get("video_url"))}
    ids = [day] + [f"{day}-{n}" for n in range(2, slots + 1)]
    todo = next((i for i in ids if i not in done), None)
    if todo is None:
        return None, f"all {slots} songs for {day} are out"
    spent, nxt = used(drops, now), next_cost(drops, shorts_via_buffer)
    if spent + nxt > budget:
        return None, (f"YouTube quota: {spent} units used today (Pacific day), the next song needs ~{nxt}, "
                      f"budget {budget}; it waits for the reset at midnight Pacific")
    return todo, f"{todo}: {spent} + ~{nxt} of {budget} units"


def plan(drops: list[dict], day: str, slots: int, budget: int, now: datetime,
         shorts_via_buffer: bool = True) -> tuple[list[str], str]:
    """Every drop id one run should make for ``day`` at once, in order: the day's missing
    slots, as many as the quota budget still has room for (renders run side by side, so a
    late start never costs the day its songs)."""
    # Existing rendered artifacts are repaired in place; never regenerate a second song for the slot.
    done = {d.get("id") for d in drops if drop_complete(d) or d.get("status") in ("held", "rejected")
            or (d.get("audio_url") and d.get("video_url"))}
    ids = [day] + [f"{day}-{n}" for n in range(2, slots + 1)]
    todo = [i for i in ids if i not in done]
    if not todo:
        return [], f"all {slots} songs for {day} are out"
    spent, each = used(drops, now), next_cost(drops, shorts_via_buffer)
    room = max(0, (budget - spent) // each)
    if room == 0:
        return [], (f"YouTube quota: {spent} units used today (Pacific day), a song needs ~{each}, "
                    f"budget {budget}; it waits for the reset at midnight Pacific")
    picked = todo[:room]
    return picked, f"{', '.join(picked)}: {spent} + {len(picked)} x ~{each} of {budget} units"


def room_for_one(drops: list[dict], budget: int, now: datetime, shorts_via_buffer: bool = True) -> tuple[bool, str]:
    """Whether one more song fits today's budget (checked again before each publish)."""
    spent, each = used(drops, now), next_cost(drops, shorts_via_buffer)
    return spent + each <= budget, f"{spent} + ~{each} of {budget} units"
