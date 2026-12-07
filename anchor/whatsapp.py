"""Send a rendered song video preview to WhatsApp for testing before or alongside publishing.

Supports Cloud API, webhook and linked Mac delivery:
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


def build_caption(meta: dict, full_url: str = "", short_url: str = "", audio_url: str = "") -> str:
    """Build review copy with clearly labeled media."""
    brief = meta.get("brief") or {}
    title = brief.get("title") or meta.get("title") or "Untitled"
    lane = brief.get("lane_name") or brief.get("lane") or ""
    bpm = brief.get("bpm") or ""
    drop_id = brief.get("id") or ""
    idea = (brief.get("theme_idea") or brief.get("theme_line") or "").strip()
    lines = [f"ANCHOR release review: {title}"]
    meta_bits = [x for x in (drop_id, lane, f"{bpm} BPM" if bpm else "") if x]
    if meta_bits:
        lines.append(" · ".join(meta_bits))
    for label, url in (("Full video (16:9)", full_url), ("Short (9:16)", short_url), ("Full audio", audio_url)):
        if url:
            lines.append(f"{label}: {url}")
    if idea:
        lines.append(idea[:240])
    return "\n".join(lines)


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


def _message_id(response: dict) -> str | None:
    messages = response.get("messages") if isinstance(response, dict) else None
    if isinstance(messages, list) and messages and isinstance(messages[0], dict):
        return messages[0].get("id")
    return None


def _failure_reason(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, OSError):
        return type(exc).__name__
    return str(exc)


def send_preview(drop_dir: Path | str, video_url: str = "", *, full_url: str = "",
                 audio_url: str = "", video_path: Path | str | None = None,
                 audio_path: Path | str | None = None,
                 doc_path: Path | str | None = None,
                 env: dict[str, str] | None = None, post=_post_json) -> dict:
    """Send the rendered full song (full MP3 audio + full 16:9 video / Short) to WhatsApp."""
    e = os.environ if env is None else env
    meta_path = Path(drop_dir) / "meta.json"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    caption = build_caption(meta, full_url, video_url, audio_url)
    brief = meta.get("brief") or {}

    token = (e.get("WHATSAPP_TOKEN") or "").strip()
    phone_id = (e.get("WHATSAPP_PHONE_NUMBER_ID") or "").strip()
    to = "".join(ch for ch in (e.get("WHATSAPP_TO") or "") if ch.isdigit())
    webhook = (e.get("WHATSAPP_WEBHOOK_URL") or "").strip()

    cloud_error = None
    if token and phone_id and to and (full_url or video_url):
        url = f"https://graph.facebook.com/{GRAPH_VERSION}/{phone_id}/messages"
        # Full videos can exceed the media size cap. Give the review both video links
        # and keep the playable audio attachment when a master is available.
        payload = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to,
                   "type": "text", "text": {"body": caption}}
        try:
            headers = {"Authorization": f"Bearer {token}"}
            if audio_url:
                audio = {**payload, "type": "audio", "audio": {"link": audio_url}}
                del audio["text"]
                try:
                    audio_response = post(url, audio, headers)
                    if not _message_id(audio_response):
                        log("whatsapp: audio attachment rejected; the review includes its link")
                except (OSError, RuntimeError):
                    log("whatsapp: audio attachment failed; the review includes its link")
            res = post(url, payload, headers)
            if not _message_id(res):
                raise RuntimeError("Cloud API returned no WhatsApp review message ID")
            log(f"whatsapp: sent full song for {brief.get('title') or drop_dir} via Cloud API")
            return {"status": "sent", "via": "cloud_api", "response": res}
        except (urllib.error.URLError, OSError, RuntimeError) as exc:
            cloud_error = {"status": "error", "via": "cloud_api", "error": _failure_reason(exc)}
            log(f"whatsapp: Cloud API send failed: {cloud_error['error']}")
            # A transport timeout may follow acceptance. Avoid a second message via the bridge
            # unless the provider definitively rejected this request.
            rejected = isinstance(exc, urllib.error.HTTPError) and 400 <= exc.code < 500
            if not webhook or not rejected:
                return cloud_error

    if webhook and (full_url or video_url):
        payload = {
            "to": to or None,
            "drop_id": brief.get("id"),
            "title": brief.get("title"),
            "lane": brief.get("lane_name"),
            "bpm": brief.get("bpm"),
            "video_url": full_url or video_url,
            "short_video_url": video_url or None,
            "full_video_url": full_url or None,
            "audio_url": audio_url or None,
            "caption": caption,
        }
        try:
            res = post(webhook, payload, {})
            if (not isinstance(res, dict) or res.get("error") or res.get("success") is False
                    or res.get("status") in ("error", "failed")):
                raise RuntimeError("webhook reported a delivery failure")
            log(f"whatsapp: sent full song for {brief.get('title') or drop_dir} via webhook")
            return {"status": "sent", "via": "webhook", "response": res}
        except (urllib.error.URLError, OSError, RuntimeError) as exc:
            reason = _failure_reason(exc)
            log(f"whatsapp: webhook send failed: {reason}")
            return {"status": "error", "via": "webhook", "error": reason}

    # Free local Mac sender via open-source Baileys (tools/whatsapp-send.mjs) when auth session exists
    auth_dir = Path(e.get("WHATSAPP_AUTH_DIR") or (Path.home() / "anchor-gpu" / "whatsapp-auth"))
    script = Path(__file__).resolve().parent.parent / "tools" / "whatsapp-send.mjs"
    has_media = any(p and Path(p).exists() for p in (video_path, audio_path, doc_path))
    if has_media and (auth_dir / "creds.json").exists() and script.exists():
        import subprocess
        cmd = ["node", str(script), "--caption", caption, "--auth", str(auth_dir)]
        if video_path and Path(video_path).exists():
            cmd += ["--video", str(video_path)]
        if audio_path and Path(audio_path).exists():
            cmd += ["--audio", str(audio_path)]
        if doc_path and Path(doc_path).exists():
            cmd += ["--doc", str(doc_path)]
        if to:
            cmd += ["--to", to]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True, text=True, timeout=180, check=True, env=e,
            )
            log(f"whatsapp: sent full song for {brief.get('title') or drop_dir} via Baileys")
            return {"status": "sent", "via": "baileys_local", "stdout": proc.stdout.strip()[:200]}
        except (subprocess.SubprocessError, OSError) as exc:
            log(f"whatsapp: local Baileys send failed: {exc}")
            return {"status": "error", "via": "baileys_local", "error": str(exc)}

    if (token and phone_id and to) or webhook:
        return cloud_error or {"status": "error", "reason": "missing video URLs"}

    log("whatsapp: skipped (set WHATSAPP_TOKEN + WHATSAPP_PHONE_NUMBER_ID + WHATSAPP_TO, WHATSAPP_WEBHOOK_URL, or link local tools/whatsapp-send.mjs)")
    return {"status": "skipped", "reason": "not configured"}
