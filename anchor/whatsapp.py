"""Send a rendered song video preview to WhatsApp for testing before or alongside publishing.

Supports two zero-dependency delivery modes (configured via environment variables / GitHub secrets):
  1. Official Meta WhatsApp Cloud API:
       WHATSAPP_TOKEN            - Meta Graph API bearer token
       WHATSAPP_PHONE_NUMBER_ID  - WhatsApp Business phone number ID
       WHATSAPP_TO               - Recipient phone number in E.164 digits (e.g. 9198XXXXXXXX)
  2. Generic webhook bridge (e.g. Make, n8n, Twilio, WAHA):
       WHATSAPP_WEBHOOK_URL      - POST endpoint receiving JSON payload with video_url & caption

When neither is configured, ``send_preview`` skips cleanly without failing the workflow.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from .util import log

GRAPH_VERSION = "v21.0"


def build_caption(meta: dict, full_url: str = "") -> str:
    """Compact WhatsApp test caption with title, lane, BPM, QC status, and full-video link."""
    brief = meta.get("brief") or {}
    title = brief.get("title") or meta.get("title") or "Untitled"
    lane = brief.get("lane_name") or brief.get("lane") or ""
    bpm = brief.get("bpm") or ""
    drop_id = brief.get("id") or ""
    idea = (brief.get("theme_idea") or brief.get("theme_line") or "").strip()
    lines = [f"ANCHOR test preview: {title}"]
    meta_bits = [x for x in (drop_id, lane, f"{bpm} BPM" if bpm else "") if x]
    if meta_bits:
        lines.append(" · ".join(meta_bits))
    if idea:
        lines.append(idea[:240])
    if full_url:
        lines.append(f"Full 16:9 video: {full_url}")
    return "\n".join(lines)[:1024]


def _post_json(url: str, payload: dict, headers: dict[str, str] | None = None, timeout: int = 20) -> dict:
    req_headers = {"Content-Type": "application/json", "User-Agent": "anchor-autopilot/1.0", **(headers or {})}
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        try:
            return json.loads(raw) if raw.strip() else {"status": resp.status}
        except ValueError:
            return {"status": resp.status, "raw": raw[:200]}


def send_preview(drop_dir: Path | str, video_url: str, *, full_url: str = "",
                 video_path: Path | str | None = None,
                 env: dict[str, str] | None = None, post=_post_json) -> dict:
    """Send the rendered video preview (Short MP4 <= 16 MB for WhatsApp) to WhatsApp."""
    e = os.environ if env is None else env
    meta_path = Path(drop_dir) / "meta.json"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    caption = build_caption(meta, full_url=full_url)
    brief = meta.get("brief") or {}

    token = (e.get("WHATSAPP_TOKEN") or "").strip()
    phone_id = (e.get("WHATSAPP_PHONE_NUMBER_ID") or "").strip()
    to = "".join(ch for ch in (e.get("WHATSAPP_TO") or "") if ch.isdigit())
    webhook = (e.get("WHATSAPP_WEBHOOK_URL") or "").strip()

    if token and phone_id and to:
        url = f"https://graph.facebook.com/{GRAPH_VERSION}/{phone_id}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "video",
            "video": {"link": video_url, "caption": caption},
        }
        try:
            res = post(url, payload, {"Authorization": f"Bearer {token}"})
            log(f"whatsapp: sent preview for {brief.get('title') or drop_dir} via Cloud API")
            return {"status": "sent", "via": "cloud_api", "response": res}
        except (urllib.error.URLError, OSError, RuntimeError) as exc:
            log(f"whatsapp: Cloud API send failed: {exc}")
            return {"status": "error", "via": "cloud_api", "error": str(exc)}

    if webhook:
        payload = {
            "to": to or None,
            "drop_id": brief.get("id"),
            "title": brief.get("title"),
            "lane": brief.get("lane_name"),
            "bpm": brief.get("bpm"),
            "video_url": video_url,
            "full_video_url": full_url or None,
            "caption": caption,
        }
        try:
            res = post(webhook, payload, {})
            log(f"whatsapp: sent preview for {brief.get('title') or drop_dir} via webhook")
            return {"status": "sent", "via": "webhook", "response": res}
        except (urllib.error.URLError, OSError, RuntimeError) as exc:
            log(f"whatsapp: webhook send failed: {exc}")
            return {"status": "error", "via": "webhook", "error": str(exc)}

    # Free local Mac sender via open-source Baileys (tools/whatsapp-send.mjs) when auth session exists
    auth_dir = Path(e.get("WHATSAPP_AUTH_DIR") or (Path.home() / "anchor-gpu" / "whatsapp-auth"))
    script = Path(__file__).resolve().parent.parent / "tools" / "whatsapp-send.mjs"
    if video_path and Path(video_path).exists() and (auth_dir / "creds.json").exists() and script.exists():
        import subprocess
        cmd = ["node", str(script), "--video", str(video_path), "--caption", caption, "--auth", str(auth_dir)]
        if to:
            cmd += ["--to", to]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True, text=True, timeout=60, check=True,
            )
            log(f"whatsapp: sent local video for {brief.get('title') or drop_dir} via Baileys")
            return {"status": "sent", "via": "baileys_local", "stdout": proc.stdout.strip()[:200]}
        except (subprocess.SubprocessError, OSError) as exc:
            log(f"whatsapp: local Baileys send failed: {exc}")
            return {"status": "error", "via": "baileys_local", "error": str(exc)}

    log("whatsapp: skipped (set WHATSAPP_TOKEN + WHATSAPP_PHONE_NUMBER_ID + WHATSAPP_TO, WHATSAPP_WEBHOOK_URL, or link local tools/whatsapp-send.mjs)")
    return {"status": "skipped", "reason": "not configured"}
