#!/usr/bin/env python3
"""
Bulk-update YouTube titles, descriptions, tags, and optional comments for ANCHOR tracks
using anchor-autopilot's built-in stdlib YouTube client (no external pip packages required).

Auth:
    Uses the same environment variables as anchor/youtube.py:
      - YT_CLIENT_ID
      - YT_CLIENT_SECRET
      - YT_REFRESH_TOKEN
    Automatically loads .env or .env.local from the repo root if present.

Usage (from /Users/anchittandon/anchor-autopilot):
    # Safe dry-run (lists matched videos and proposed updates, writes nothing):
    python3 tools/bulk_update_youtube_seo.py

    # Apply to specific tracks first:
    python3 tools/bulk_update_youtube_seo.py --apply --only "Comet,Underground Fever Dream"

    # Apply to all matched tracks and post engagement comments:
    python3 tools/bulk_update_youtube_seo.py --apply --post-comments
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from anchor.config import load_profile
from anchor.youtube import YouTube, YouTubeError, clean_tags, clean_text


TRACK_PACK: list[dict[str, Any]] = [
    {
        "match_key": "comet",
        "title": "Comet - Dark Melodic Electronic for Late Night Focus | ANCHOR",
        "description": (
            "Comet is a dark melodic electronic track built for late-night drives, "
            "deep focus, and quiet momentum. Clean low-end, steady pulse, no unnecessary clutter.\n\n"
            "Full ANCHOR playlist: https://www.youtube.com/playlist?list=PLSA3gW62zSYE\n\n"
            "Sound: Dark melodic electronic, atmospheric synth groove\n"
            "Best for: Late-night coding, night drives, deep work\n"
            "Project: ANCHOR\n\n"
            "#darktechno #melodicelectronic #latenightdrive #anchormusic"
        ),
        "tags": [
            "dark melodic techno",
            "late night focus music",
            "night drive electronic",
            "atmospheric techno",
            "underground electronic music",
            "coding focus techno",
            "dark synth groove",
            "ANCHOR",
        ],
        "comment": (
            "Built this one for the 2 AM stretch when everything finally gets quiet. "
            "Headphones or car speakers - where are you listening?"
        ),
    },
    {
        "match_key": "lift off",
        "title": "Lift Off - Fast Electronic & Hard Groove Track | ANCHOR",
        "description": (
            "Lift Off is a tight, high-energy electronic track made to get momentum going fast. "
            "Short runtime, clean percussion, built to hit right out of the gate.\n\n"
            "Full ANCHOR playlist: https://www.youtube.com/playlist?list=PLSA3gW62zSYE\n\n"
            "Sound: Fast electronic, driving hard groove\n"
            "Best for: Warm-ups, gym sets, high-energy sprints\n"
            "Project: ANCHOR\n\n"
            "#hardgroove #technomusic #workouttechno #anchormusic"
        ),
        "tags": [
            "hard groove techno",
            "fast electronic music",
            "gym techno track",
            "driving club groove",
            "underground techno 2026",
            "short techno banger",
            "workout electronic",
            "ANCHOR",
        ],
        "comment": (
            "Kept this one at 2:36 on purpose - straight to the point, no wasted bars. "
            "Would you want a 5-minute extended cut?"
        ),
    },
    {
        "match_key": "transmit spiral",
        "title": "Transmit Spiral - Hypnotic Underground Techno | ANCHOR",
        "description": (
            "Transmit Spiral leans into hypnotic, looping underground techno textures "
            "designed to lock you into a steady rhythm. Best played loud or on good headphones.\n\n"
            "Sound: Hypnotic techno, rolling percussion\n"
            "Best for: Deep focus, late-night sessions, underground sets\n"
            "Project: ANCHOR\n\n"
            "#hypnotictechno #undergroundtechno #darkgroove #anchormusic"
        ),
        "tags": [
            "hypnotic techno",
            "underground techno",
            "minimal dark techno",
            "rolling techno groove",
            "loop techno",
            "club techno 2026",
            "focus electronic music",
            "ANCHOR",
        ],
        "comment": (
            "Tried to make the loop feel like it never quite settles. "
            "Did it lock you in or did it feel too short at 2:16?"
        ),
    },
    {
        "match_key": "hard groove techno mix 2026",
        "is_mix_anchor": True,
        "title": "Hard Groove Techno Mix 2026 | Underground Club & Focus Set - ANCHOR Vol. 2",
        "description": (
            "Hard Groove Techno Mix 2026 (Vol. 2) is a continuous 10-minute underground techno set "
            "built for intense focus, gym sessions, and late-night drives. Steady groove, punchy kicks, "
            "and tight transitions from start to finish.\n\n"
            "Full ANCHOR playlist: https://www.youtube.com/playlist?list=PLSA3gW62zSYE\n\n"
            "Sound: Hard groove techno, underground club mix\n"
            "Best for: Gym workouts, deep work sprints, night driving\n"
            "Project: ANCHOR\n\n"
            "#hardgroovetechno #technomix2026 #undergroundtechno #anchormusic"
        ),
        "tags": [
            "hard groove techno mix 2026",
            "underground techno set",
            "techno mix for gym",
            "hard groove mix",
            "2026 techno playlist",
            "dark techno focus mix",
            "club techno mix",
            "ANCHOR",
        ],
        "comment": (
            "Drop a timestamp for the section that hits hardest - I am putting together Vol. 3 next "
            "and want to lean into the groove you rate most."
        ),
    },
    {
        "match_key": "rogue frequency",
        "title": "Rogue Frequency - Raw Industrial & Dark Techno | ANCHOR",
        "description": (
            "Rogue Frequency brings raw synth distortion and a tight industrial kick "
            "for listeners who prefer darker, grittier electronic tracks.\n\n"
            "Sound: Dark industrial techno, gritty bassline\n"
            "Best for: Heavy training, late-night builds, dark electronic playlists\n"
            "Project: ANCHOR\n\n"
            "#industrialtechno #darktechno #electronicmusic #anchormusic"
        ),
        "tags": [
            "industrial techno",
            "dark techno 2026",
            "raw techno",
            "gritty electronic music",
            "heavy bass techno",
            "underground rave music",
            "dark club track",
            "ANCHOR",
        ],
        "comment": (
            "Wanted this one to sound slightly off-axis and raw compared to cleaner mixes. "
            "Too gritty or just right?"
        ),
    },
    {
        "match_key": "chamber piston",
        "title": "Chamber Piston - Driving Hard Techno & Mechanical Groove | ANCHOR",
        "description": (
            "Chamber Piston is built around a tight, mechanical drum pattern and relentless forward drive. "
            "Designed for people who want raw rhythm with zero fluff.\n\n"
            "Sound: Mechanical hard techno, driving percussion\n"
            "Best for: Running, lifting, high-tempo focus\n"
            "Project: ANCHOR\n\n"
            "#hardtechno #hardgroove #technobeats #anchormusic"
        ),
        "tags": [
            "hard techno 2026",
            "driving techno",
            "mechanical techno groove",
            "peak time techno",
            "underground warehouse techno",
            "fast techno track",
            "ANCHOR",
        ],
        "comment": "This one was all about the drum pocket. Rate the groove 1 to 10.",
    },
    {
        "match_key": "then do it",
        "title": "Then Do It - High-Energy Electronic Groove for Execution | ANCHOR",
        "description": (
            "Then Do It is a 3-minute electronic push for when you need to stop overthinking "
            "and just ship the work. Clean build, sharp payoff, steady energy throughout.\n\n"
            "Sound: Driving electronic, energetic dark groove\n"
            "Best for: Getting unstuck, workouts, deadline sprints\n"
            "Project: ANCHOR\n\n"
            "#electronicmusic #focusmusic #technogroove #anchormusic"
        ),
        "tags": [
            "high energy electronic music",
            "motivation techno",
            "execution music",
            "coding sprint playlist",
            "gym electronic groove",
            "driving house techno",
            "ANCHOR",
        ],
        "comment": "What are you putting off right now while this plays?",
    },
    {
        "match_key": "silent transmission",
        "title": "Silent Transmission - Deep Atmospheric Electronic | ANCHOR",
        "description": (
            "Silent Transmission slows the pulse slightly for a deeper, nocturnal electronic feel. "
            "Layered pads, restrained bass, and plenty of space to think.\n\n"
            "Sound: Deep atmospheric electronic, nocturnal techno\n"
            "Best for: Late-night reading, coding, solo drives\n"
            "Project: ANCHOR\n\n"
            "#atmosphericelectronic #deeptechno #nightdrive #anchormusic"
        ),
        "tags": [
            "deep atmospheric electronic",
            "nocturnal techno",
            "late night ambient techno",
            "deep focus electronic",
            "minimal melodic techno",
            "night drive music",
            "ANCHOR",
        ],
        "comment": (
            "This is the track for 1 AM when the city finally goes quiet. "
            "Where in the world are you tuning in from?"
        ),
    },
    {
        "match_key": "stay with me",
        "title": "Stay With Me - Melodic Electronic & Emotional Groove | ANCHOR",
        "description": (
            "Stay With Me pairs warm melodic hooks with a steady club-ready bassline. "
            "Less aggressive than the warehouse tracks, built for repeat listens after dark.\n\n"
            "Sound: Melodic electronic, emotional house and techno crossover\n"
            "Best for: Evening drives, winding down, melodic electronic playlists\n"
            "Project: ANCHOR\n\n"
            "#melodichouse #melodictechno #electronicmusic #anchormusic"
        ),
        "tags": [
            "melodic house",
            "melodic techno 2026",
            "emotional electronic music",
            "late night melodic groove",
            "afterhours electronic",
            "chill club track",
            "ANCHOR",
        ],
        "comment": (
            "A bit more melodic than the usual ANCHOR sound - should I do more tracks in this lane "
            "or stick strictly to the harder stuff?"
        ),
    },
    {
        "match_key": "robot love",
        "title": "Robot Love - Retro-Futuristic Electro & Synth Groove | ANCHOR",
        "description": (
            "Robot Love blends punchy electro rhythms with crisp, retro-futuristic synth lines. "
            "A 4-minute groove built for late-night drives and cyberpunk aesthetics.\n\n"
            "Sound: Modern electro, retro-futuristic synth groove\n"
            "Best for: Night drives, gaming, synth-electronic playlists\n"
            "Project: ANCHOR\n\n"
            "#electromusic #synthgroove #darkelectronic #anchormusic"
        ),
        "tags": [
            "electro music 2026",
            "retro futuristic synth",
            "dark electro groove",
            "cyberpunk driving music",
            "synth techno",
            "underground electro",
            "ANCHOR",
        ],
        "comment": (
            "Leaned heavy into classic electro synths on this one. "
            "Does the second half hit better than the intro?"
        ),
    },
    {
        "match_key": "where it begins",
        "title": "Where It Begins - 6-Minute Progressive Dark Techno Journey | ANCHOR",
        "description": (
            "Where It Begins takes its time. A full 6-minute progressive dark techno cut "
            "that builds layer by layer instead of rushing to a 30-second drop.\n\n"

            "Sound: Progressive dark techno, extended club arrangement\n"
            "Best for: Deep focus blocks, long drives, DJ transitions\n"
            "Project: ANCHOR\n\n"
            "#progressivetechno #darktechno #extendedmix #anchormusic"
        ),
        "tags": [
            "progressive dark techno",
            "6 minute techno track",
            "extended techno mix",
            "hypnotic progressive techno",
            "underground club track",
            "deep work techno",
            "ANCHOR",
        ],
        "comment": (
            "Most tracks today rush to the drop in 20 seconds - let this one breathe for 6 full minutes. "
            "Worth the slow build?"
        ),
    },
    {
        "match_key": "absolute force",
        "title": "Absolute Force - Heavy Peak-Time Techno & Bass | ANCHOR",
        "description": (
            "Absolute Force is built for maximum impact: heavy kick, tight low-end pressure, "
            "and peak-time warehouse energy compressed into under three minutes.\n\n"
            "Sound: Peak-time hard techno, heavy club bass\n"
            "Best for: PR sets at the gym, peak-hour playlists, high-intensity sprints\n"
            "Project: ANCHOR\n\n"
            "#peaktimetechno #hardtechno #gymtechno #anchormusic"
        ),
        "tags": [
            "peak time techno",
            "heavy bass techno",
            "gym hard techno",
            "warehouse techno 2026",
            "aggressive techno track",
            "underground rave techno",
            "ANCHOR",
        ],
        "comment": (
            "Save this for your heaviest set of the week. "
            "What track do you usually pair with energy like this?"
        ),
    },
    {
        "match_key": "time to peak",
        "title": "Time To Peak - Fast Hard Groove Sprint Track | ANCHOR",
        "description": (
            "Time To Peak cuts straight to the peak-hour pocket. Two minutes of fast, "
            "relentless groove designed to keep the pace high without slowing down.\n\n"
            "Sound: Fast hard groove, high-tempo club techno\n"
            "Best for: HIIT intervals, running sprints, quick energy resets\n"
            "Project: ANCHOR\n\n"
            "#hardgroove #fasttechno #techno2026 #anchormusic"
        ),
        "tags": [
            "fast hard groove",
            "2 minute techno track",
            "high tempo techno",
            "HIIT workout techno",
            "club groove 2026",
            "underground hard groove",
            "ANCHOR",
        ],
        "comment": (
            "Two minutes flat, zero filler. Too short or the exact right length for a quick reset?"
        ),
    },
    {
        "match_key": "kindness needs truth",
        "title": "Kindness Needs Truth - Deep Melodic & Reflective Electronic | ANCHOR",
        "description": (
            "Kindness Needs Truth is a slower, more reflective electronic piece built around "
            "tension and honesty. Clean arrangement, grounded groove, made for late-night listening.\n\n"
            "Sound: Deep melodic electronic, reflective groove\n"
            "Best for: Late-night walks, writing, quiet focus\n"
            "Project: ANCHOR\n\n"
            "#melodicelectronic #deephouse #latenightmusic #anchormusic"
        ),
        "tags": [
            "reflective electronic music",
            "deep melodic electronic",
            "late night walk music",
            "emotional minimal techno",
            "chill underground electronic",
            "ANCHOR",
        ],
        "comment": "The title says it all. Built this one slower so it actually has room to sit with you.",
    },
    {
        "match_key": "cut loose",
        "title": "Cut Loose - Raw Club Groove & Driving Electronic | ANCHOR",
        "description": (
            "Cut Loose strips everything down to bass, percussion, and movement. "
            "An uncomplicated club groove built to clear your head after a long day.\n\n"
            "Sound: Raw club groove, driving house and techno\n"
            "Best for: Friday night drives, workouts, club warm-ups\n"
            "Project: ANCHOR\n\n"
            "#clubgroove #hardgroove #technomusic #anchormusic"
        ),
        "tags": [
            "raw club groove",
            "driving techno house",
            "friday night electronic",
            "underground club music",
            "workout groove track",
            "ANCHOR",
        ],
        "comment": "No complicated buildup on this one - just groove from bar one. Headphones or loud speakers?",
    },
    {
        "match_key": "no control",
        "title": "No Control - High-Tension Dark Techno | ANCHOR",
        "description": (
            "No Control pushes the tension up with urgent percussion and dark synth pressure. "
            "Three minutes of tight, driving underground techno.\n\n"
            "Sound: Dark peak-time techno, high-tension synths\n"
            "Best for: Intense workouts, night drives, dark techno mixes\n"
            "Project: ANCHOR\n\n"
            "#darktechno #undergroundtechno #rave #anchormusic"
        ),
        "tags": [
            "high tension dark techno",
            "underground rave track",
            "dark synth techno",
            "driving club techno",
            "late night dark electronic",
            "ANCHOR",
        ],
        "comment": "Turn the volume up 20% before the 1:30 mark on this one.",
    },
    {
        "match_key": "crossing the line",
        "title": "Crossing The Line - Driving Dark Electronic & Techno | ANCHOR",
        "description": (
            "Crossing The Line sits right on the edge between melodic tension and raw club energy. "
            "Tight structure, heavy low-end, built for momentum.\n\n"
            "Sound: Dark melodic techno, driving electronic\n"
            "Best for: Deep focus, night drives, gym playlists\n"
            "Project: ANCHOR\n\n"
            "#darktechno #melodictechno #electronicmusic #anchormusic"
        ),
        "tags": [
            "dark melodic techno",
            "driving electronic track",
            "underground techno 2026",
            "night drive techno",
            "focus electronic beat",
            "ANCHOR",
        ],
        "comment": (
            "Which works better for you - the melodic build in the first minute "
            "or the heavier switch after?"
        ),
    },
    {
        "match_key": "underground fever dream",
        "title": "Underground Fever Dream - Hypnotic Late-Night Techno | ANCHOR",
        "description": (
            "Underground Fever Dream captures that hazy 3 AM warehouse atmosphere - hypnotic synths, "
            "pulsing low-end, and a groove that stays in your head after it ends.\n\n"
            "Sound: Hypnotic underground techno, hazy late-night electronic\n"
            "Best for: Afterhours playlists, late-night focus, underground club sets\n"
            "Project: ANCHOR\n\n"
            "#undergroundtechno #hypnotictechno #afterhours #anchormusic"
        ),
        "tags": [
            "underground fever dream",
            "afterhours techno",
            "3am warehouse techno",
            "hypnotic dark electronic",
            "underground club track 2026",
            "ANCHOR",
        ],
        "comment": (
            "One of my favorite titles and moods on the channel so far. "
            "Does it feel more 3 AM warehouse or 3 AM highway drive?"
        ),
    },
    {
        "match_key": "the vibe",
        "title": "The Vibe (Official Video) - Retro Grid & Melodic Electronic | ANCHOR",
        "description": (
            "Official music video for The Vibe by ANCHOR. Four and a half minutes of steady, "
            "atmospheric electronic groove paired with a dark neon grid aesthetic.\n\n"

            "Sound: Melodic electronic, atmospheric synth groove\n"
            "Best for: Late-night sessions, visual background, synth-electronic fans\n"
            "Project: ANCHOR\n\n"
            "#electronicmusic #synthwave #officialmusicvideo #anchormusic"
        ),
        "tags": [
            "the vibe official music video",
            "melodic electronic music video",
            "dark neon electronic",
            "synth groove music video",
            "underground electronic artist",
            "ANCHOR",
        ],
        "comment": (
            "Put extra time into matching the visual pacing to the track on this one. "
            "What moment hit best?"
        ),
    },
    {
        "match_key": "lost",
        "title": "Lost (Official Video) - Dark Atmospheric Electronic | ANCHOR",
        "description": (
            "Official music video for Lost by ANCHOR. A tight, moody three-minute electronic track "
            "about moving through noise until you find your own signal.\n\n"
            "Sound: Dark atmospheric electronic, moody synth-driven groove\n"
            "Best for: Night drives, headphones-on listening, dark electronic playlists\n"
            "Project: ANCHOR\n\n"
            "#darkelectronic #officialmusicvideo #latenightvibes #anchormusic"
        ),
        "tags": [
            "lost official music video",
            "dark atmospheric electronic",
            "moody electronic track",
            "underground music video 2026",
            "night drive electronic",
            "ANCHOR",
        ],
        "comment": (
            "Short, dark, and direct. Let me know if you want more full visual videos "
            "like Lost and The Vibe."
        ),
    },
    {
        "match_key": "built through the fire",
        "title": "Built Through the Fire (Extended Mix) - Heavy Driving Electronic | ANCHOR",
        "description": (
            "Built Through the Fire (Extended Mix) is a 4:34 resilience track with heavy percussion, "
            "gritty warmth, and a long, steady burn built for tough sessions.\n\n"

            "Sound: Heavy driving electronic, extended dark club mix\n"
            "Best for: Gym sessions, late-night building, high-pressure sprints\n"
            "Project: ANCHOR\n\n"
            "#extendedmix #hardtechno #workoutmusic #anchormusic"
        ),
        "tags": [
            "built through the fire extended mix",
            "heavy driving electronic",
            "resilience workout music",
            "extended club mix 2026",
            "dark electronic anthem",
            "ANCHOR",
        ],
        "comment": (
            "Extended mixes hit different when you are locked into a long session. "
            "Should I keep dropping extended cuts alongside the shorter tracks?"
        ),
    },
    {
        "match_key": "lucky drawer",
        "title": "Lucky Drawer (Extended Mix) - Deep Underground Electronic | ANCHOR",
        "description": (
            "Lucky Drawer (Extended Mix) stretches out over 5+ minutes of crisp, rolling underground groove. "
            "Built for uninterrupted listening, DJ blends, and late-night flow.\n\n"

            "Sound: Deep underground electronic, extended club mix\n"
            "Best for: Deep work, DJ sets, long night drives\n"
            "Project: ANCHOR\n\n"
            "#extendedmix #undergroundelectronic #deeptechno #anchormusic"
        ),
        "tags": [
            "lucky drawer extended mix",
            "deep underground electronic",
            "5 minute electronic mix",
            "dj friendly extended mix",
            "deep techno groove 2026",
            "ANCHOR",
        ],
        "comment": (
            "Five minutes of clean groove with room to breathe. "
            "Favorite part - the opening build or the back half?"
        ),
    },
]


def load_dotenv_files() -> None:
    """Load simple KEY=VALUE pairs from .env.local or .env in repo root without overriding env."""
    for name in (".env.local", ".env"):
        path = REPO_ROOT / name
        if not path.exists():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val


def normalize_text(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", value.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def extract_title_stem(title: str) -> str:
    head = re.split(r"\s*[|\-(]\s*", title, maxsplit=1)[0]
    return normalize_text(head)


def match_video(track: dict[str, Any], videos: list[dict[str, Any]]) -> dict[str, Any] | None:
    key = normalize_text(track["match_key"])
    for video in videos:
        if extract_title_stem(video.get("title", "")) == key:
            return video
    for video in videos:
        if key in normalize_text(video.get("title", "")):
            return video
    return None


def render_description(template: str, mix_url: str | None, chapters_text: str | None) -> str:
    text = template
    if mix_url and "playlist?list=PLSA3gW62zSYE" in text:
        text = text.replace(
            "Full ANCHOR playlist: https://www.youtube.com/playlist?list=PLSA3gW62zSYE",
            f"Full ANCHOR mix: {mix_url}",
        )
    if chapters_text:
        parts = text.split("\n\n", 1)
        if len(parts) == 2:
            text = f"{parts[0]}\n\n{chapters_text.strip()}\n\n{parts[1]}"
        else:
            text = f"{text}\n\n{chapters_text.strip()}"
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return clean_text(text)


_AI_LINE_RE = re.compile(
    r"(?i)(made with ai\b|ai[- ]generated|ai[- ]assisted|ai use disclosed|#aimusic\b)"
)
_AI_TAG_RE = re.compile(r"(?i)(^ai$|\bai\s*music\b|ai[- ]generated|ai[- ]assisted|\baimusic\b)")
_BOILERPLATE_RE = re.compile(r"(?i)\bhard,\s*dry,\s*and\s*in\s*no\s*hurry\.\s*")
_ISO_DURATION_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")


def duration_seconds(iso_duration: str | None) -> int:
    if not iso_duration:
        return 0
    m = _ISO_DURATION_RE.match(iso_duration)
    if not m:
        return 0
    h, mins, s = (int(x or 0) for x in m.groups())
    return h * 3600 + mins * 60 + s


def is_short_video(video: dict[str, Any]) -> bool:
    dur = duration_seconds(video.get("duration"))
    if 0 < dur <= 65:
        return True
    desc = (video.get("description") or "").lower()
    tags = [t.lower() for t in (video.get("tags") or [])]
    return "#shorts" in desc or "shorts" in tags


def scrub_description_and_tags(video: dict[str, Any]) -> tuple[str, list[str], bool]:
    """Strip AI mentions and stale boilerplate from any video or Short, add a clean
    follow/engagement CTA, and ensure #anchormusic is present. Returns (desc, tags, changed)."""
    orig_desc = video.get("description") or ""
    orig_tags = list(video.get("tags") or [])
    short = is_short_video(video)

    cleaned_lines: list[str] = []
    for raw_line in orig_desc.splitlines():
        line = raw_line
        if _AI_LINE_RE.search(line):
            tokens = line.split()
            if tokens and all(tok.startswith("#") for tok in tokens):
                kept_tags = [tok for tok in tokens if not _AI_LINE_RE.search(tok)]
                if kept_tags:
                    cleaned_lines.append(" ".join(kept_tags))
            continue
        line = _BOILERPLATE_RE.sub("", line).rstrip()
        cleaned_lines.append(line)

    desc = "\n".join(cleaned_lines)
    desc = re.sub(r"\n{3,}", "\n\n", desc).strip()

    lower_desc = desc.lower()
    has_cta = any(
        phrase in lower_desc
        for phrase in ("@at_anchor", "subscribe", "drop a comment", "follow @")
    )
    if not has_cta:
        cta = (
            "Follow @AT_ANCHOR for more underground cuts. Drop a comment if this hit."
            if short
            else "Built for late-night drives, heavy gym sets, and deep focus. Subscribe to @AT_ANCHOR for new cuts."
        )
        lines = desc.splitlines()
        if lines and lines[-1].strip().startswith("#"):
            hash_line = lines.pop()
            body = "\n".join(lines).rstrip()
            desc = f"{body}\n\n{cta}\n\n{hash_line}" if body else f"{cta}\n\n{hash_line}"
        else:
            desc = f"{desc}\n\n{cta}" if desc else cta

    lines = desc.splitlines()
    if lines and lines[-1].strip().startswith("#"):
        existing_hashes = [h for h in lines[-1].split() if h.startswith("#") and not _AI_LINE_RE.search(h)]
        lower_hashes = {h.lower() for h in existing_hashes}
        if "#anchormusic" not in lower_hashes:
            existing_hashes.append("#anchormusic")
            lower_hashes.add("#anchormusic")
        if short and "#shorts" not in lower_hashes:
            existing_hashes.append("#shorts")
        if len(existing_hashes) > 4:
            must_keep = [h for h in existing_hashes if h.lower() in ("#anchormusic", "#shorts")]
            others = [h for h in existing_hashes if h.lower() not in ("#anchormusic", "#shorts")]
            existing_hashes = [*others[: max(0, 4 - len(must_keep))], *must_keep]
        lines[-1] = " ".join(existing_hashes)
        desc = "\n".join(lines)
    else:
        default_hashes = "#hardtechno #anchormusic #shorts" if short else "#electronicmusic #undergroundtechno #anchormusic"
        desc = f"{desc}\n\n{default_hashes}".strip()

    desc = re.sub(r"\n{3,}", "\n\n", desc).strip()
    desc = clean_text(desc)

    new_tags = [t for t in orig_tags if not _AI_TAG_RE.search(t)]
    if not any(t.lower() == "anchor" for t in new_tags):
        new_tags.append("ANCHOR")
    if not any(t.lower() == "anchor music" for t in new_tags):
        new_tags.append("ANCHOR music")
    if short and not any(t.lower() == "shorts" for t in new_tags):
        new_tags.append("shorts")
    new_tags = clean_tags(new_tags)

    changed = (desc != clean_text(orig_desc)) or (new_tags != clean_tags(orig_tags))
    return desc, new_tags, changed


def post_comment(yt: YouTube, video_id: str, text: str) -> str:
    resp = yt._json(
        "POST",
        "commentThreads",
        {"part": "snippet"},
        {
            "snippet": {
                "videoId": video_id,
                "topLevelComment": {"snippet": {"textOriginal": text}},
            }
        },
    )
    return resp.get("id", "")


def print_channel_audit(videos: list[dict[str, Any]]) -> None:
    shorts = [v for v in videos if is_short_video(v)]
    fulls = [v for v in videos if not is_short_video(v)]
    ai_hits = [
        v for v in videos
        if _AI_LINE_RE.search(v.get("description") or "")
        or any(_AI_TAG_RE.search(t) for t in (v.get("tags") or []))
    ]
    print(f"Channel Audit: {len(videos)} total ({len(fulls)} full videos, {len(shorts)} Shorts).")
    print(f"Videos still containing AI text/tags: {len(ai_hits)}")
    top = sorted(videos, key=lambda v: (v.get("view", 0), v.get("like", 0)), reverse=True)[:5]
    if top:
        print("Top 5 videos by views:")
        for v in top:
            kind = "Short" if is_short_video(v) else "Full"
            print(
                f"  - [{kind}] {v.get('title', '')} | "
                f"views={v.get('view', 0)}, likes={v.get('like', 0)}, comments={v.get('comment', 0)}"
            )
    print()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Bulk-update ANCHOR YouTube metadata using anchor-autopilot's stdlib YouTube client."
    )
    parser.add_argument(
        "--mode",
        choices=("pack", "scrub", "all"),
        default="pack",
        help="pack = 22 flagship tracks; scrub = strip AI text & add CTAs across all channel videos/Shorts; all = both.",
    )
    parser.add_argument(
        "--chapters-json",
        type=Path,
        default=None,
        help="Optional JSON file mapping lowercase track name to chapter timestamps.",
    )
    parser.add_argument(
        "--only",
        type=str,
        default="",
        help="Comma-separated list of track names to update (pack mode, e.g. 'Comet,Lost').",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Max number of videos to update in this run (0 = default: all in pack mode, 120 in scrub mode).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Execute live YouTube API updates. Without this flag, runs in safe dry-run mode.",
    )
    parser.add_argument(
        "--post-comments",
        action="store_true",
        help="Post the engagement comment on each updated pack video (requires --apply and youtube.force-ssl scope).",
    )
    return parser.parse_args()


def main() -> None:
    load_dotenv_files()
    args = parse_args()

    chapters_map: dict[str, str] = {}
    if args.chapters_json:
        if not args.chapters_json.exists():
            sys.exit(f"Chapters file not found: {args.chapters_json}")
        raw_chapters = json.loads(args.chapters_json.read_text(encoding="utf-8"))
        chapters_map = {normalize_text(k): str(v) for k, v in raw_chapters.items()}

    only_filter = {normalize_text(x) for x in args.only.split(",") if x.strip()}

    profile = load_profile()
    channel_id = profile.artist["youtube_channel_id"]

    try:
        yt = YouTube()
    except YouTubeError as exc:
        sys.exit(
            f"YouTube credentials missing: {exc}\n"
            "Set YT_CLIENT_ID, YT_CLIENT_SECRET, and YT_REFRESH_TOKEN in your shell "
            "or in /Users/anchittandon/anchor-autopilot/.env.local, then re-run."
        )

    videos = yt.channel_videos(channel_id)
    print(f"Found {len(videos)} uploaded videos on channel {channel_id}.\n")
    print_channel_audit(videos)

    mix_url: str | None = None
    for track in TRACK_PACK:
        if track.get("is_mix_anchor"):
            mix_vid = match_video(track, videos)
            if mix_vid:
                mix_url = f"https://youtu.be/{mix_vid['id']}"
                print(f"Resolved Mix Link: {mix_url}\n")
            break

    matched = 0
    updated = 0
    comments_posted = 0
    comment_scope_warned = False
    unmatched: list[str] = []
    touched_ids: set[str] = set()

    if args.mode in ("pack", "all"):
        pack_limit = args.limit if (args.mode == "pack" and args.limit) else 0
        for track in TRACK_PACK:
            key = normalize_text(track["match_key"])
            if only_filter and key not in only_filter:
                continue

            full_candidates = [v for v in videos if not is_short_video(v)]
            video = match_video(track, full_candidates) or match_video(track, videos)
            if not video:
                unmatched.append(track["match_key"])
                continue

            matched += 1
            if pack_limit and matched > pack_limit:
                break

            video_id = video["id"]
            touched_ids.add(video_id)
            new_title = clean_text(track["title"])
            new_desc = render_description(
                track["description"],
                mix_url=mix_url,
                chapters_text=chapters_map.get(key),
            )
            new_tags = clean_tags(track["tags"])

            print(f"[PACK {video_id}] ({video.get('privacy', '?')}, views={video.get('view', 0)})")
            print(f"  OLD TITLE: {video.get('title', '')}")
            print(f"  NEW TITLE: {new_title}")
            print(f"  TAGS ({len(new_tags)}): {', '.join(new_tags)}")

            if not args.apply:
                print("  MODE: DRY-RUN (pass --apply to write changes)\n")
                continue

            yt.update_video(video, title=new_title, description=new_desc, tags=new_tags)
            updated += 1
            print("  STATUS: UPDATED")

            if args.post_comments and track.get("comment") and not comment_scope_warned:
                try:
                    cid = post_comment(yt, video_id, track["comment"])
                    comments_posted += 1
                    print(f"  COMMENT POSTED ({cid}) - pin in Studio: https://studio.youtube.com/video/{video_id}/comments")
                except YouTubeError as exc:
                    if "403" in str(exc) or "SCOPE" in str(exc):
                        comment_scope_warned = True
                        print(
                            "  WARNING: Skipping comments (YT_REFRESH_TOKEN lacks youtube.force-ssl scope). "
                            "Re-run `python3 -m anchor youtube-auth` to enable automated comments."
                        )
                    else:
                        print(f"  WARNING: Comment failed for {video_id}: {exc}")
            print()

    if args.mode in ("scrub", "all"):
        scrub_limit = args.limit if args.limit else 120
        scrub_candidates = 0
        scrub_updated = 0
        ordered = sorted(videos, key=lambda v: (v.get("view", 0), v.get("published", "")), reverse=True)
        for video in ordered:
            vid = video["id"]
            if vid in touched_ids or video.get("privacy") == "private":
                continue
            new_desc, new_tags, changed = scrub_description_and_tags(video)
            if not changed:
                continue
            scrub_candidates += 1
            if scrub_candidates > scrub_limit:
                continue

            kind = "SHORT" if is_short_video(video) else "FULL"
            print(f"[SCRUB {kind} {vid}] views={video.get('view', 0)} | {video.get('title', '')}")
            if not args.apply:
                print("  MODE: DRY-RUN (would strip AI mentions / add follow CTA & #anchormusic)")
                continue

            yt.update_video(video, title=clean_text(video.get("title", "")), description=new_desc, tags=new_tags)
            scrub_updated += 1
            updated += 1
            print("  STATUS: SCRUBBED")

        remaining = max(0, scrub_candidates - scrub_limit)
        print(
            f"\nScrub summary: {scrub_candidates} needed cleanup, "
            f"{scrub_updated if args.apply else min(scrub_candidates, scrub_limit)} "
            f"{'updated' if args.apply else 'queued in this batch'}, {remaining} remaining for next batch."
        )

    mode_label = f"LIVE APPLY ({args.mode})" if args.apply else f"DRY-RUN ({args.mode})"
    print(f"\nDone ({mode_label}). Pack matched: {matched}, Total updated: {updated}, Comments posted: {comments_posted}.")
    if args.apply:
        est_units = updated * 50 + comments_posted * 50
        print(f"Estimated YouTube API write quota used: ~{est_units} units.")
    if unmatched:
        print(f"Unmatched pack tracks ({len(unmatched)}): {', '.join(unmatched)}")


if __name__ == "__main__":
    main()
