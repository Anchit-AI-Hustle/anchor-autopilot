"""The daily brief: what today's ANCHOR drop sounds and looks like.

Everything is seeded by the date, so a re-run of the same day reproduces the same
brief (handy for retries), while the catalog history keeps consecutive days distinct.
"""
from __future__ import annotations

import os
import random
import re
from datetime import date as Date, datetime, timezone

from . import genres, music as musiclib
from . import originality, themes
from . import songbook, songbook_club
from .config import Lane, Profile
from .music import SHAPES, arc, arrangement, section_names, structure
from .titles import make_title
from .util import iso, rng, seed_from, split_drop_id


def post_time(profile: Profile, day: str, slot: int = 1) -> datetime:
    """When a drop goes live: the day's first song at schedule.post_time_utc, later songs of
    the same day at schedule.extra_post_times_utc in order (Anchit, 2026-10-24: several songs
    a day). ``day`` may also be a drop id ("2026-10-25-2"), which carries its own slot."""
    day, id_slot = split_drop_id(day)
    slot = max(slot, id_slot)
    times = [profile.schedule["post_time_utc"], *profile.schedule.get("extra_post_times_utc", [])]
    hh, mm = (int(x) for x in times[min(slot, len(times)) - 1].split(":"))
    d = Date.fromisoformat(day)
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=timezone.utc)


def slot_group(profile: Profile, day: str, slot: int) -> str:
    """The genre group of a day's ``slot`` (1-based): schedule.slot_groups turned one step a day,
    so every day has each group once and a different group leads each day."""
    groups = list(profile.schedule.get("slot_groups") or [])
    if not groups:
        return "any"
    turn = Date.fromisoformat(day).toordinal()
    # schedule.first_slot_group (Anchit, 2026-11-10: "if you are making hard tech, then ensure
    # hard tech songs are made"): the day's first song, the one that most often makes it, is
    # always that group; the other slots turn through the rest one step a day
    first = profile.schedule.get("first_slot_group")
    if first and first in groups:
        if slot == 1:
            return first
        rest = [g for g in groups if g != first] or groups
        return rest[(turn + slot - 2) % len(rest)]
    return groups[(turn + slot - 1) % len(groups)]


def slot_lanes(profile: Profile, day: str, slot: int) -> tuple[Lane, ...]:
    """The active lanes a slot may draw from: its genre group's, or all of them for "any" (and
    for a group with no active lane, so a slot never comes up empty)."""
    group = slot_group(profile, day, slot)
    active = profile.active_lanes
    picked = tuple(l for l in active if l.group == group) if group != "any" else ()
    return picked or active


def make_brief(profile: Profile, day: str, history: list[dict], attempt: int = 0,
               avoid_titles: tuple[str, ...] = (), variant: str = "", *, lane_id: str | None = None,
               song: "songbook.Song | None" = None, instrumental: bool = False,
               bpm_wanted: int | None = None, duration_wanted: int | None = None) -> dict:
    """Build the brief for drop ``day``: a date (YYYY-MM-DD, the day's first song) or a date
    and slot (YYYY-MM-DD-2, its second). ``history`` is newest-first. Everything is seeded by
    the drop id, so the second song of a day is a different record, never a re-roll."""
    drop_id = day
    day, slot = split_drop_id(drop_id)
    Date.fromisoformat(day)  # validates the date
    # ``variant`` draws a different lane, song and sound for the same slot: a slot whose song keeps
    # failing the gate (2026-11-14-2: breaks 9 to 56 in twelve takes over two runs) is not tried
    # with the same song again (Anchit, 2026-11-14: "uploaded as soon as they are created")
    seed_key = (drop_id, variant) if variant else (drop_id,)
    r = rng("anchor-brief", *seed_key)
    # earlier drops, including an earlier slot of the same day
    past = sorted(
        (d for d in history if (d.get("date", ""), d.get("id") or d.get("date", "")) < (day, drop_id)),
        key=lambda d: (d.get("date", ""), d.get("id") or d.get("date", "")),
        reverse=True,
    )
    recent = past[:3]

    # sound lane: weighted, never the same lane two days running, recent lanes down-weighted
    last_lane = past[0]["lane"] if past else None
    recent_lanes = [d.get("lane") for d in recent]
    lanes, weights = [], []
    active = slot_lanes(profile, day, slot)
    for lane in active:
        if lane.id == last_lane and len(active) > 1:
            continue
        lanes.append(lane)
        weights.append(max(1, lane.weight * 3 - 2 * recent_lanes.count(lane.id)))
    lane = r.choices(lanes, weights=weights, k=1)[0]
    # the Music Studio (Jarvis) names the lane from the prompt and brings its own song: the same
    # brief, caption, palette and arrangement rules as a drop, only the choice is the user's
    studio = lane_id is not None
    if studio:
        lane = profile.lane(lane_id)

    # visual family: none of the last 3
    recent_fams = {d.get("family") for d in recent}
    fam_pool = [f for f in profile.families if f.id not in recent_fams] or list(profile.families)
    family = r.choice(fam_pool)

    groove_group = "hiphop" if lane.id == "rap" else (lane.group or "")
    groove_bank = (profile.music.get("grooves") or {}).get(groove_group, [])
    recent_grooves = {d.get("groove_variant") for d in past[:8] if d.get("groove_variant")}
    groove_pool = [g for g in groove_bank if g not in recent_grooves] or list(groove_bank)
    groove_variant = r.choice(groove_pool) if groove_pool else None

    # key: none of the last 3
    recent_keys = {d.get("key") for d in recent}
    keys = [k for k in profile.music["keys"] if k not in recent_keys] or profile.music["keys"]
    key = r.choice(keys)

    bpm = r.randint(lane.bpm[0], lane.bpm[1])
    if bpm_wanted:
        bpm = max(lane.bpm[0] - 10, min(lane.bpm[1] + 10, int(bpm_wanted)))
    # length and shape are drawn for the day too: two records of the same length cut to the
    # same shape share a timeline, and that is most of what "sounds the same" means
    lo, hi = profile.music.get("duration_range_s") or (profile.music["duration_s"], profile.music["duration_s"])
    duration_s = r.randint(int(lo), int(hi))
    recent_shapes = {d.get("shape") for d in past[:2] if d.get("shape")}
    shape_pool = [s for s in SHAPES if s not in recent_shapes] or list(SHAPES)
    shape = r.choice(shape_pool)
    # the song itself: a whole song from the songbook, written by a songwriter and used once
    # (Anchit, 2026-11-07: "proper theme selection and lyrics ... written as humans ... choose
    # the song name based on theme and lyrics"); the line-pool themes only when the book is dry
    check, title_report = originality.checker(), {}
    if not studio:
        song = songbook.pick(songbook.load(), lane.group or "any", rng("anchor-song", *seed_key), history,
                             used_titles=[d.get("title", "") for d in history] + list(profile.artist["existing_titles"]),
                             avoid_titles=tuple(avoid_titles), taken=check, report=title_report,
                             # A failed slot must try a different song on its next variant.
                             # Re-prioritising the only cinematic-ready song on every variant
                             # made all four retries select the same track, even with new seeds.
                             prefer=_cinematic_ready() if not variant else frozenset(),
                             last=_storyless(profile))
    if duration_wanted:
        duration_s = max(60, min(int(profile.music.get("max_duration_s", 300)), int(duration_wanted)))
    # the tempo follows what the song is about, inside its genre's own range (Anchit, 2026-11-29:
    # "ensure appropriate and apt bpm for each song as per its respective theme and genre"): a
    # defiant song sits at the top of the lane, a tender one at the bottom
    if song is not None and not bpm_wanted:
        bpm = themed_bpm(lane, song, bpm)
    bpm = max(BPM_MIN, min(BPM_MAX, int(bpm)))
    theme = None
    # the chant lanes (hard tech, psy) sing the club cut: a few lines, instrumental drops
    # (Anchit, 2026-11-15: "all songs dont need to have constant lyrics throughout the song")
    club = song is not None and lane.voice == "chant" and not instrumental
    if song is not None and not club:
        # a long song (Model B, Kindness Needs Truth) gets the time to sing every word (2026-11-08)
        duration_s = max(duration_s, songbook.length_s(song, int(lo), int(hi),
                                                       int(profile.music.get("max_duration_s", 300))))
    if song is None:
        # what the song is about: a theme none of the last 20 songs had (artist/themes.toml)
        theme = themes.pick(themes.load(), rng("anchor-theme", *seed_key), past,
                            used_titles=[d.get("title", "") for d in history] + list(profile.artist["existing_titles"]),
                            avoid_titles=tuple(avoid_titles))
    sound = pick_palette(profile, rng("anchor-sound", *seed_key), past, group=lane.group or "", lane=lane)
    energy_type = musiclib.pick_energy(lane.group or "", r, [d.get("energy_type") for d in past[:2] if d.get("energy_type")])
    r_state = r.getstate()
    style = compose_style(profile, lane, r, bpm=bpm, duration_s=duration_s, shape=shape,
                          story=theme_line(song.about) if song else theme.idea, sound=sound, key=key,
                          groove_variant=groove_variant, energy_type=energy_type,
                          vocals=("Vocals: none, instrumental" if instrumental else
                                  (songbook_club.club_vocals_line(song) if club else
                                   songbook_club.rap_vocals_line(rap_vocals(lane, song)) if lane.voice == "rap"
                                   else songbook.vocals_line(song)) if song else None))

    if club and len(style["caption"]) >= 1560:
        # the caption's budget (1560): the club vocals line gives up words of the voice first
        r.setstate(r_state)
        style = compose_style(profile, lane, r, bpm=bpm, duration_s=duration_s,
                              shape=shape, story=theme_line(song.about), sound=sound, key=key,
                              groove_variant=groove_variant, energy_type=energy_type,
                              vocals=songbook_club.club_vocals_line(song, room=max(8, 44 - (len(style["caption"]) - 1555))))
    used_titles = [d.get("title", "") for d in history] + list(profile.artist["existing_titles"])
    # a name the singer could not say clearly on an earlier take is not tried again for this song
    used_titles += list(avoid_titles)
    recent_titles = [d.get("title", "") for d in past[:10]] + list(profile.artist["existing_titles"])
    # never a title that is already a song anywhere (MusicBrainz, iTunes, Deezer), not just
    # on this channel (Anchit, 2026-10-24); a songbook song is named by its own hook
    if song is not None:
        title = song.title
        title_report.update(source="songbook", song=song.id)
    else:
        # the name comes from the theme, sharing no word with any earlier ANCHOR title (Anchit,
        # 2026-10-31); only when every title of the theme is taken does the old word list name it
        title = themes.title(theme, rng("anchor-title", *seed_key), used_titles, taken=check, report=title_report,
                             recent_titles=[d.get("title", "") for d in past])
    if title is None:
        title = make_title(profile.titles, rng("anchor-title", *seed_key), used_titles, recent_titles,
                           taken=check, report=title_report)
    if instrumental:
        lyrics = ""
    elif club:
        lyrics = songbook_club.club_cut(song, lane.group or "", shape)
    elif song is not None and lane.voice == "rap":
        # Outrun Your Shadow's shape: full verses, two drops that are music with one chant
        lyrics = songbook_club.rap_cut(song, shape)
    elif song is not None:
        lyrics = song.lyrics
    else:
        lyrics = vocal_sheet(profile, title, duration_s, tuple(style["textures"]), shape, rng("anchor-voice", *seed_key),
                             mode=lane.voice, theme=theme, group=lane.group or "",
                             rotate=Date.fromisoformat(day).toordinal() * 3 + (slot - 1) * 7)

    brief = {
        "id": drop_id,
        "date": day,
        "slot": slot,
        "attempt": attempt,
        "seed": seed_from("anchor-audio", drop_id, attempt) % 2_000_000_000,
        "title": title,
        "lane": lane.id,
        "lane_name": lane.name,
        "theme": song.id if song else theme.id,
        "theme_line": theme_line(song.about) if song else theme.idea,
        "sound": sound,
        "theme_name": song.title if song else theme.name,
        "theme_idea": song.about if song else theme.idea,
        "form": song.form if song else "chant",
        "model": song.model if song else "",
        "genre_group": lane.group or "any",
        # what the lane is in the genre knowledge (artist/genres.toml) and the video's look from it
        "genres": genres.for_lane(profile, lane.id),
        "visual_mood": genres.visual(genres.for_lane(profile, lane.id)),
        "bpm": bpm,
        "key": key,
        "family": family.id,
        "family_name": family.name,
        "caption": style["caption"],
        "engine_caption": style.get("engine_caption", ""),
        "lyrics": lyrics,
        "arrangement": "instrumental" if instrumental else "club" if club else ("song" if song is not None else "chant"),
        "vocal_style": (song.voice if song else
                        "rap verses and a shouted title chant hook" if lane.voice == "rap" else "whispers and a shouted crowd chant"),
        "textures": style["textures"],
        "mood": style["mood"],
        "special": style["special"],
        "negative": lane_negative(profile, lane),
        "duration_s": duration_s,
        "shape": shape,
        "groove_variant": groove_variant,
        "energy_type": energy_type,
        "short_s": int(profile.music["short_s"]),
        "genre_line": lane.genre_line,
        "style_line": lane.style_line,
        "post_at": iso(post_time(profile, day, slot)),
    }
    if check is not None:
        brief["title_check"] = title_report
    brief.update(describe(profile, brief))
    return brief


# How each section is voiced: whispered in the quiet sections, shouted as a crowd chant where
# the kick is in. The words sit under the section tag, the way an ACE-Step lyrics sheet is
# written, and the delivery rides in the tag so the model knows how to say them.
VOICE = {
    "intro": ("whispered voice", "whisper"),
    "build": ("whispered voice getting louder", "whisper2"),
    "drop": ("shouted crowd chant", "chant"),
    "breakdown": ("whispered voice", "whisper"),
    "build2": ("shouted crowd chant building", "shout"),
    "drop2": ("shouted crowd chant", "chant"),
    "outro": ("whispered voice", "whisper"),
}
# A rap lane raps where the chant lanes whisper over a building groove; the drops still chant
# the title, so the hook is the name of the record on every lane.
VOICE_RAP = {**VOICE,
             "build": ("rap verse, confident flow on the beat", "rap"),
             "breakdown": ("rap verse, laid-back flow over the groove", "rap"),
             "build2": ("rap verse, faster flow building to the hook", "rap")}


def section_tag(tag: str, kind: str = "") -> str:
    """The tag a lyrics sheet uses for a section: a rap section is a Verse, the rest keep their name."""
    tag = tag.rstrip("2")
    if kind == "rap":
        return "Verse"
    return {"build": "Build-Up"}.get(tag, tag.capitalize())


def _couplets(lines: list[str], r, k: int | None = None, rotate: int | None = None) -> list[str]:
    """Rhymed couplets (lines 0-1, 2-3, ...) drawn as pairs, each joined as two sung lines.
    With ``rotate`` a genre bank is walked in turn from that point (consecutive songs start
    further on), so a week of songs spreads over the whole bank instead of drawing the same
    favourite couplets again."""
    pairs = [lines[i:i + 2] for i in range(0, len(lines) - 1, 2)]
    if rotate is not None and pairs:
        start = rotate % len(pairs)
        pairs = (pairs[start:] + pairs[:start])[:k or len(pairs)]
    else:
        pairs = r.sample(pairs, k=min(k or len(pairs), len(pairs)))
    return ["\n".join(dict.fromkeys(p)) for p in pairs]


def vocal_sheet(profile: Profile, title: str, duration_s: int, textures: tuple[str, ...], shape: str, r,
                mode: str = "chant", theme=None, group: str = "", rotate: int = 0) -> str:
    """The lyrics field: every section's tag, then its words.

    The theme gives rhymed couplets about a concrete human moment; the genre group adds its
    own delivery from ``[music.lyric_styles.<group>]``:
      psy       occasional whispered mantra only when it appears in the written sheet
      hardtech  theme-led MC lines in the builds and concise crowd responses in the drops
      rap       grounded resilience bars followed by the theme's own story couplets
      hiphop    reflective story couplet followed by a denser supporting couplet
    The drops carry the title; the title is reinforced in the breakdown and second build, not
    pasted onto every verse. Every choice comes from ``r``.
    """
    voice = profile.music["voice"]
    style = (profile.music.get("lyric_styles") or {}).get(group) or {}
    pool_w = list(theme.whispers) if theme else list(voice["whispers"])
    # the drops answer the title with the theme's own crowd shouts, so they differ song to song
    pool_s = list(theme.chants if theme else voice["shouts"])
    sung = _couplets(pool_w, r, 3) if theme else [r.choice(pool_w) for _ in range(3)]
    while len(sung) < 3:
        sung.append(sung[-1])
    shout = r.choice(pool_s)
    chant = title.upper()
    quiet_lines = [sung[0], sung[2], sung[1]]
    build = sung[1]
    # A mantra is an occasional colour, not a compulsory signature on every psy record.
    # When selected it belongs in the breakdown only; intro and outro stay distinct.
    include_mantra = bool(style.get("mantras")) and r.random() < 0.30
    if include_mantra:
        m = _couplets(style["mantras"], r, 1, rotate=rotate)
        quiet_lines[1] = f"{m[0]}\n{sung[2]}"
    mc = None
    if style.get("bars") and mode != "rap":
        # Hard techno keeps its MC energy but carries the chosen theme into the build.
        mc = _couplets(style["bars"], r, 2, rotate=rotate)
        story = _couplets(list(theme.rap), r, 1, rotate=rotate) if theme and theme.rap else [sung[1]]
        build = f"{story[0]}\n{mc[0]}"
    words = {
        "whisper": lambda i: quiet_lines[i] if i < len(quiet_lines) else quiet_lines[-1],
        "whisper2": lambda i: build,
        "chant": lambda i: (
            f"{sung[0]}\n{title}" if shape == "early" else
            f"{title}\n{sung[1]}" if shape == "peak" else
            f"{sung[1]}\n{title}\n{shout.capitalize()}" if shape == "twice" else
            f"{title}\n{sung[0]}\n{sung[2]}"),
        "shout": lambda i: mc[-1] if mc else f"{sung[1]}\n{title}",
    }
    voices = VOICE
    if mode == "rap":
        story = _couplets(list(theme.rap) if theme else list(voice["rap"]), r)
        if style.get("bars") and style.get("mix_story"):
            heavy = _couplets(style["bars"], r, rotate=rotate)   # hip hop: story then a heavy couplet
            verses = [f"{story[i % len(story)]}\n{heavy[i % len(heavy)]}" for i in range(6)]
        elif style.get("bars"):
            support = _couplets(style["bars"], r, rotate=rotate)   # rap: a grounded supporting couplet
            verses = [f"{support[i % len(support)]}\n{story[i % len(story)]}" for i in range(6)]   # then the theme story
        else:
            verses = [f"{story[(2 * i) % len(story)]}\n{story[(2 * i + 1) % len(story)]}" for i in range(6)]
        words["rap"] = lambda i: verses[i % len(verses)]
        voices = VOICE_RAP
    names = section_names(duration_s, shape)
    out, quiet, verse = [], 0, 0
    for (tag, direction), name in zip(arrangement(duration_s, textures, shape), names):
        delivery, kind = voices.get(name, ("sung voice", "whisper"))
        line = quiet_lines[-1] if name == "outro" and kind == "whisper" else words[kind](verse if kind == "rap" else quiet)
        if kind == "whisper":
            quiet += 1
        if kind == "rap":
            verse += 1
        # A bare section tag must never contain a direction that could be sung.
        # The title is reinforced in the hook/build; story verses stay about the theme.
        if name == "build2" or (kind == "whisper" and name == "breakdown"):
            line = f"{line}\n{title}"
        out.append(f"[{section_tag(tag, kind)}]\n{line}")
    return "\n\n".join(out)


PALETTE_PARTS = ("lead", "bass", "drums", "melody", "chords")
PALETTE_GAP = 8          # a lead sound or a melody shape comes back only after this many songs


def lane_negative(profile: Profile, lane: Lane) -> str:
    """What the model must not make. A rap lane's own list replaces the channel's (it cannot ban
    rap verses); a chant lane's own list is added to the channel's, so it still bans rap."""
    if lane.voice == "rap" or not lane.negative:
        return lane.negative or profile.music["negative"]
    seen, out = set(), []
    for term in (profile.music["negative"] + ", " + lane.negative).split(","):
        term = term.strip()
        if term and term.lower() not in seen:
            seen.add(term.lower())
            out.append(term)
    return ", ".join(out)


CAPTION_BUDGET = 1700
ENGINE_CAPTION_MAX = 512       # ACE-Step 1.5 inference docs: caption, max 512 characters
BPM_MIN = 140                  # Anchit, 2026-12-31: all songs strictly between 140 and 300 BPM
BPM_MAX = 300
RAP_MASTERING = "club master, rap loud and clear over a tight low end, not boomy"
# the lanes of artist/lanes.toml: the channel's "lead and chords loud over the drums" argued with
# "kick up front" in the same sentence, and the songs came out 66 to 90 percent low end (2026-11-29)
CLUB_MASTERING = "club master, kick and bass tight and controlled, mids and highs clear, stabs and hats cutting through, not boomy"


# how hard a song of each kind drives, 0 (the bottom of its lane's tempo) to 1 (the top)
ENERGY = {"defiance": 0.9, "drive": 0.85, "escape": 0.7, "awakening": 0.6, "ritual": 0.55, "truth": 0.5,
          "inner-demons": 0.4, "devotion": 0.2}
FORM_ENERGY = {"revolt": 0.1, "celebration": 0.1, "confession": -0.15, "letter": -0.15}


def energy(song) -> float:
    """How hard the song drives, from what it is about (its family) and how it is told (its form)."""
    return max(0.0, min(1.0, ENERGY.get(getattr(song, "family", ""), 0.5) + FORM_ENERGY.get(getattr(song, "form", ""), 0.0)))


def themed_bpm(lane: Lane, song, drawn: int) -> int:
    """The song's tempo inside the lane's range: its energy sets where, the day's draw moves it by
    one either way so two songs of one kind are not the same number."""
    lo, hi = lane.bpm
    return max(lo, min(hi, round(lo + energy(song) * (hi - lo)) + (int(drawn) % 3) - 1))


CLAUSE_BREAKS = {"and", "until", "while", "when", "where", "so", "but", "that", "before", "after", "which", "because"}
DANGLING_TAIL = {"a", "an", "and", "the", "with", "of", "to", "for", "my", "that", "in", "on", "who", "is", "are",
                 "i", "we", "his", "her", "their", "your", "but", "or", "as", "at", "from", "into", "by", "will",
                 "would", "can", "could", "must", "may", "might", "shall", "should", "open", "finding", "making",
                 "swear", "dare", "left", "straight", "sits", "never", "still", "not", "only", "just", "very",
                 "one", "every", "all", "some", "what"}


def theme_line(about: str, room: int = 72) -> str:
    """What the song is about, for the prompt: its first whole clause that fits, never a sentence
    cut mid-thought ("about I stop saving my strength for some later day and push heart")."""
    text = " ".join(str(about or "").split())
    if len(text) <= room:
        return text.rstrip(".")
    best = ""
    for i, ch in enumerate(text[:room + 1]):
        if ch in ",;:." and i >= 24:
            best = text[:i]
    if not best:
        # break before a coordinating or subordinating clause word so the first clause stands whole
        words = text[:room].rsplit(" ", 1)[0].split()
        cut = None
        for idx in range(len(words) - 1, 3, -1):
            if words[idx].strip(",;:.").lower() in CLAUSE_BREAKS:
                cand = " ".join(words[:idx]).rstrip(",;:. ")
                if len(cand) >= 24:
                    cut = words[:idx]
                    break
        words = cut if cut is not None else words
        while len(words) > 4 and words[-1].strip(",;:.").lower() in DANGLING_TAIL:
            words.pop()
        best = " ".join(words)
    return best.rstrip(",;:. ")


def rap_span(bpm: int) -> str:
    """How long one rap line lasts. Six to eight syllables in one bar is 5 to 6 a second at 165 BPM,
    the top of a clear rap; faster than that the line takes the half-time bar (two bars of the kick)."""
    return "bar" if bpm <= 165 else f"half-time bar at {round(bpm / 2)} BPM"


def rap_vocals(lane: Lane, song) -> str:
    """A rap song's vocal layer: the songwriter's voice (its first words: who raps) with the
    lane's delivery (artist/lanes.toml, from Outrun Your Shadow and Red Dust Warning), not the
    song sheet's own flow words ("double time bars" fall off the beat at 181 BPM, 2026-11-21)."""
    if not lane.vocals:
        return songbook.vocals_line(song)
    who = song.voice.split(",")[0].strip()
    if len(who) > 70:
        # cut on a word and never leave a dangling "and a" (2026-11-21: "duet of ... with a quick nasal flow and a")
        who = who[:70].rsplit(" ", 1)[0]
        while who.split() and who.split()[-1].lower() in {"a", "an", "and", "the", "with", "of", "who", "in", "on", "over", "his", "her"}:
            who = who.rsplit(" ", 1)[0]
    return lane.vocals.format(rapper=who, singer=who)


def pick_palette(profile: Profile, r, history: list[dict], gap: int = PALETTE_GAP,
                 group: str = "", lane: Lane | None = None) -> dict | None:
    """The sound of one song: a lead, a bass, a drum kit, a melody shape and a chord feel from
    ``[music.palette.<group>]`` (the lane's genre group: a hip hop song gets boom bap or trap
    drums and an 808, a psy song a rolling psy bassline), else ``[music.palette]``. No lead or
    melody of the last ``gap`` songs, no bass, kit or chords of the last few, and never the
    exact set of an earlier song. None without a palette."""
    pal = profile.music.get("palette")
    if lane is not None and lane.palette:
        # the lane's own instruments (artist/lanes.toml): never another genre's brass or chords
        pal = lane.palette
    elif not pal:
        return None
    elif isinstance(pal.get(group), dict):
        # Pure rap uses the hip-hop instrument bank; techno-rap hybrids keep their own rap bank.
        palette_group = "hiphop" if lane is not None and lane.id == "rap" else group
        pal = pal[palette_group] if isinstance(pal.get(palette_group), dict) else pal[group]
    banks = {"lead": pal["leads"], "bass": pal["basses"], "drums": pal["drums"], "melody": pal["melodies"],
             "chords": pal["chords"]}
    gaps = {"lead": gap, "melody": gap, "bass": 4, "drums": 4, "chords": 3}
    past = [d.get("sound") or {} for d in history]
    seen = {tuple(p.get(k) for k in PALETTE_PARTS) for p in past if p}
    for _ in range(200):
        out = {}
        for part, bank in banks.items():
            recent = {p.get(part) for p in past[:gaps[part]]}
            out[part] = r.choice([x for x in bank if x not in recent] or list(bank))
        if tuple(out[k] for k in PALETTE_PARTS) not in seen:
            return out
    return out


def _join_engine_caption(parts: list[str], optional: tuple[str, ...] = ()) -> str:
    """Join whole caption clauses, adding optional clauses only when they fit whole.

    The native caption is budgeted before it is written, so this is a safeguard
    rather than a truncator: a clause that would push the caption past the
    engine limit is left out instead of being cut mid-thought.
    """
    clean = [part.strip().rstrip(".,; ") for part in parts if part and part.strip()]
    caption = ". ".join(clean) + "."
    for part in optional:
        part = part.strip().rstrip(".,; ")
        if part and len(caption) + 1 + len(part) + 1 <= ENGINE_CAPTION_MAX:
            caption = caption[:-1] + f". {part}."
    return songbook.short(caption, ENGINE_CAPTION_MAX)


# Anchit, 2026-12-23: "songs sound too distorted". The lanes' own words asked the model for it, some of
# them three times in one caption, so what it is told is the same drive without the dirt.
_CLEANER = tuple((re.compile(a, re.I), b) for a, b in (
    (r"-distorted\b", ""), (r"\bdistorted clipped\b", "distorted"), (r"\bscreaming distorted 303\b", "squelching resonant 303"),
    (r"\bdistorted and screaming\b", "liquid and resonant"), (r"\bscreams back\b", "sings back"), (r"\bscream back\b", "sing back"),
    (r"\bscreaming\b", "soaring"), (r"\bscreams\b", "swells"), (r"\bscream\b", "swell"),
    (r"\bscreeching\b", "soaring"), (r"\bscreech(?= lead)", "stab"), (r"\bscreech\w*\b", "stab"),
    (r"\bclipped\b", "tight"), (r"\boverdriven\b", "warm"), (r"\b(loud|blown-out) and saturated\b", r"\1 and clear"), (r"\bblown-out\b", "big"),
    (r"\bsaturation\b", "warmth"), (r"\bsaturat\w*\b", "warm"), (r"\bdistortion\b", "power"),
    (r"\bdistorted (?=(?:[\w-]+ ){0,3}(?:kick|rumble|bass|bassline|808|303)\b)", "deep "), (r"\bdistorted\b", "clean"), (r"\bdistort\w*\b", "bend"),
    (r"\bnoisy\b", "crisp"), (r"\b(deep|clean|warm|tight) (?:\1 )+", r"\1 "), (r"\bdeep deep\b", "deep")))


def undistorted(text: str) -> str:
    for a, b in _CLEANER:
        text = a.sub(b, text)
    return text


def _native_engine_caption(*, genre: str, bpm: int, groove: str, timing: str,
                           voice_short: str, sound: dict | None,
                           textures: tuple[str, ...], mood: str, story: str,
                           special: str, energy_type: str, shape: str,
                           mix_short: str, players: str = "",
                           subgenre: str = "", key: str = "",
                           drop_style: str = "") -> str:
    """Write the caption ACE-Step actually reads, natively for 512 characters.

    Packs genre, subgenre/style, BPM & key, beat/groove, hook & sounds, audio elements,
    vocals, mood, energy arc, special moment, story, and studio mix cleanly inside 512 chars.
    """
    rap = bool(timing)
    tempo_key = f"{bpm} BPM, {key}" if key else f"{bpm} BPM"
    if sound:
        hook = (f"Hook: {songbook.short(sound.get('lead') or '', 28)} playing "
                f"{songbook.short(sound.get('melody') or '', 42)}")
        # Separate optional clauses: drums, bass, chords, subgenre style and audio elements fit when room allows.
        palette = tuple(part for part in (
            songbook.short(sound.get("drums") or "", 32),
            songbook.short(sound.get("bass") or "", 32),
            songbook.short(sound.get("chords") or "", 26),
        ) if part)
    else:
        hook = f"Hook: {songbook.short(', '.join(textures[:2]), 64)}"
        palette = ()
    style_clause = f"Style: {songbook.short(subgenre, 28)}" if subgenre else ""
    elements = f"Elements: {songbook.short(', '.join(textures[:2]), 32)}" if textures else ""
    energy = {
        "rave": "intimate intro, breathing breakdown",
        "peak": "rising build, breakdown, massive finale",
        "minimal": "hypnotic pulse, spacious breakdown, controlled peak",
    }.get(energy_type, "intimate intro, breathing breakdown")
    shape_cue = {
        "classic": "second drop",
        "early": "early first drop, second drop",
        "peak": "late breakdown, final drop",
        "twice": "second drop, transformed melodic reprise",
    }.get(shape, "second drop")
    drop_cue = songbook.short(drop_style, 46) if drop_style else "explosive drop"
    parts = [
        genre,
        tempo_key,
        timing or songbook.short(groove, 42 if rap else 46),
        hook,
        players,
        songbook.short(voice_short, 84),
        f"Mood: {songbook.short(mood, 38)}" if mood else "",
        f"Energy arc: {energy}, {drop_cue}, {shape_cue}",
        f"Special moment: {songbook.short(special, 44 if rap else 48)}" if special else "",
    ]
    story_clause = f"Story: {songbook.short(story, 44)}" if story else ""
    # with the Indian players named there is less room, and what the song is about goes before the kit
    optional = (story_clause, *palette, style_clause, elements, mix_short) if players else (*palette, story_clause, style_clause, elements, mix_short)
    return _join_engine_caption(parts, optional=optional)



DROP_STYLES = (
    "acid 303 switch-up drop with resonant filter sweep",
    "half-time sub-bass impact drop breaking into full-speed groove",
    "rolling hardgroove percussion drop with syncopated tom bounce",
    "euphoric melodic synth-lead climax drop over punchy kick",
    "fake-out silence drop slamming into distorted bassline",
    "stripped warehouse kick-and-rumble drop building layers every 4 bars",
    "psychedelic arpeggio cascade drop with wide stereo lift",
)


def _join_drop_cue(energy: str, shape_cue: str, drop_style: str) -> str:
    return f"Energy arc: {energy}, {shape_cue}" + (f"; Drop: {songbook.short(drop_style, 46)}" if drop_style else "")


def _engine_caption_tail(parts, optional):
    return _join_engine_caption(parts, optional=optional)


def compose_style(profile: Profile, lane: Lane, r, *, bpm: int, duration_s: int, shape: str = "classic",
                  story: str = "", sound: dict | None = None, vocals: str | None = None,
                  groove_variant: str | None = None, energy_type: str = "rave", key: str = "",
                  drop_style: str | None = None) -> dict:
    """The producer's brief, written the way a strong Suno/ACE-Step prompt is written.

    Nine layers, in this order, then compressed into prose: genre -> era/aesthetic -> mood
    with a trajectory -> tempo and groove -> instruments and when they enter -> vocals ->
    production -> arrangement arc (what happens over time) -> one special moment. The
    arranger (caption) and the songwriter (lyrics field, section tags with directions) are
    told the same story, so the render does not sound equally loud from first bar to last.

    The lane fixes genre, era, groove and production; the day rotates textures, mood arc
    and special moment from the lane's own lists, so consecutive days in one lane differ in
    the layers a listener notices most. Every choice comes from ``r`` and is reproducible.
    """
    music = profile.music
    textures = tuple(r.sample(list(lane.textures), k=3))
    mood = r.choice(lane.mood_arcs)
    special = r.choice(lane.special_moments)
    # a human voice named the way ACE-Step reads it (2026-11-02): drawn after the other picks so
    # the textures, mood and moment of a day stay what they were
    voice = music.get("voice", {})
    singer = r.choice(voice.get("singers") or ["warm natural human vocal"])
    rapper = r.choice(voice.get("rappers") or ["natural human rapper"])
    t0, t1, t2 = textures
    # a lane of two or more genres: who plays which part of the bar is worked out, one genre per
    # part (anchor/fusion.py), not written by hand per lane
    from . import fusion, genres as genremod
    ids = genremod.for_lane(profile, lane.id) if lane.feel else []
    groove = fusion.groove(ids, bpm) if len(ids) >= 2 and fusion.knows(ids) else lane.groove
    if groove_variant:
        groove = f"{groove}; {groove_variant}"
    # the raga and its players, drawn on their own so a day's other picks stay what they were
    players = ""
    from .producer import india
    if india.belongs(lane.group or "", bpm):
        players = india.caption(random.Random(f"india:{lane.id}:{bpm}:{mood}:{special}"), "major" not in key.lower())
    layers = [
        lane.caption,                                                   # 1 genre + core sound
        lane.era,                                                       # 2 era / sonic world
        f"Mood: {mood}{f', the story: {story}' if story else ''}. Feel: {lane.feel or music['feel']}",   # 3 mood + what it is about
        # a rap at mashup speed rides the half-time pocket (artist/lanes.toml flow, 2026-11-21:
        # "there is no sync in the music and the lyrics")
        f"{bpm} BPM{f', {key}' if key else ''}, {groove}" + (f", {lane.flow.format(half=round(bpm / 2), span=rap_span(bpm))}" if lane.flow else ""),   # 4 tempo / rhythm
        (f"Instruments: {sound['drums']}, {sound['bass']}, {sound['lead']} playing {sound['melody']} "
         f"over {sound['chords']}; Elements: {t0} intro, {t1} build, {t2} breakdown"
         if sound else
         f"Instruments: punchy kick and bouncing bass carry it; Elements: {t0} sits under the intro, "
         f"{t1} arrives with the build, {t2} owns the breakdown") + (f"; {players}" if players else ""),      # 5 instruments + elements + entry
        vocals or (lane.vocals or ((music.get("lyric_styles") or {}).get(lane.group or "") or {}).get("vocals")
                   or music["vocals"]).format(singer=singer, rapper=rapper),   # 6 vocals: a person
        # a rap is mastered for the voice: the words loud and clear over the drums
        f"Production: {lane.production}; "
        + (RAP_MASTERING if lane.voice == "rap" else CLUB_MASTERING if lane.feel else music['mastering']),   # 7 production
        f"Arrangement: {songbook.short(arc(duration_s, textures, shape, energy_type), 190)}",  # 8 arrangement arc
        f"Special moment: {songbook.short(special, 100)}",              # 9 special moment
    ]
    layers = [undistorted(x) for x in layers]                           # before it is measured: the cleaner words are shorter
    caption = ". ".join(part.rstrip(".") for part in layers if part) + "."
    # the caption's budget (1700): preserve the arrangement arc and sound; drop the optional
    # special moment and mood before sacrificing any core production layer.
    for drop in (8, 1, 7):
        if len(caption) < CAPTION_BUDGET:
            break
        layers[drop] = ""
        caption = ". ".join(part.rstrip(".") for part in layers if part) + "."
    if len(caption) >= CAPTION_BUDGET:
        caption = songbook.short(caption, CAPTION_BUDGET - 1)
    # what the engine reads: ACE-Step 1.5 takes a caption of at most 512 characters (its inference
    # docs) and was trained on short ones; the nine layers above ran to 1,700 and the voice, the
    # production and the arrangement sat past where it listens. The same facts, shortest first.
    voice_line = layers[5]
    if "none, instrumental" in voice_line.lower():
        voice_short = "instrumental, no vocals"
    elif "a chanted hook" in voice_line:
        who = "female" if "female" in voice_line else "male"
        voice_short = f"expressive {who} voice, every word clear, a few spoken lines and a chanted hook, long instrumental passages"
    elif lane.voice == "rap":
        voice_short = voice_line.replace("Vocals: ", "").split(",")[0] + ", natural rhythmic rap flow on the beat, the title chanted as the hook"
    else:
        voice_short = songbook.short(voice_line.replace("Vocals: ", ""), 90)
    mix_short = ("rap loud and clear, warm analog master, organic groove"
                 if lane.voice == "rap" and "instrumental" not in voice_short
                 else "warm analog studio master, organic groove, crisp punch")
    shape_cues = {
        "classic": "memorable evolving motif, contrasting drops, breakdown",
        "early": "early first drop, two drops and a breakdown",
        "peak": "layered build, melodic variation, breakdown",
        "twice": "second drop, transformed melodic reprise",
    }
    shape_short = shape_cues.get(shape, shape_cues["classic"])
    energy_short = {
        "rave": "Energy arc: intimate intro, explosive drop, breathing breakdown",
        "peak": "Energy arc: rising build, peak drop, breakdown, massive finale",
        "minimal": "Energy arc: hypnotic pulse, spacious breakdown, controlled peak",
    }.get(energy_type, "Energy arc: intimate intro, explosive drop, breathing breakdown")
    mood_short = songbook.short(mood, 36) if mood else ""
    genre = lane.genre_line.split(",")[0]
    timing = ""
    if lane.voice == "rap" and "instrumental" not in voice_short:
        # Keep the pocket in the caption ACE-Step actually sees, along with room for every rhyme.
        if lane.group == "hiphop":
            timing = f"backbeat at {round(bpm / 2)} BPM, breathe after rhymes"
        else:
            timing = f"four-on-floor through rap, one line per {rap_span(bpm)}, breathe at rhymes"
        space = {
            "acidrap": "303 answers between lines",
            "acidtrap": "303 slides answer lines",
            "psyrap": "delay tails between lines",
            "hardtechrap": "metal stabs after rhymes",
            "allgenresrap": "textures shift per verse",
        }.get(lane.id, "pull lead back under words")
        timing += f", {space}"
        voice_short = songbook.short(voice_short.split(",")[0], 36) + ", whispers, clear rap and chanted hook"
    # Native 512-character caption by default. ANCHOR_ENGINE_CAPTION=legacy keeps
    # the previous compressed caption available for controlled A/B renders with
    # the same brief, seed and guidance; anything else uses the native caption.
    if (os.environ.get("ANCHOR_ENGINE_CAPTION") or "native").lower() == "legacy":
        if sound:
            limits = {"drums": 34, "bass": 32, "lead": 28, "melody": 40, "chords": 28}
            timbre = [songbook.short(sound.get(part) or "", limit) for part, limit in limits.items()]
        else:
            genre = songbook.short(lane.caption, 110)
            timbre = [songbook.short(f"{t0}, {t1}", 60)]
        groove_short = "" if timing else songbook.short(groove_variant or groove, 48)
        parts = [songbook.short(genre, 48), f"{bpm} BPM", mood_short, energy_short, timing,
                 songbook.short(voice_short, 84), *timbre, groove_short, shape_short]
        engine_caption = ". ".join(x.rstrip("., ") for x in parts if x) + "."
        if len(engine_caption) + len(mix_short) + 1 <= ENGINE_CAPTION_MAX:
            engine_caption += f" {mix_short}"
        engine_caption = songbook.short(engine_caption, ENGINE_CAPTION_MAX)
    else:
        sub_parts = [p.strip() for p in (*lane.genre_line.split(",")[1:], *(lane.style_line or "").split(","))
                     if p.strip() and p.strip().lower() != genre.lower()]
        subgenre = ", ".join(list(dict.fromkeys(sub_parts))[:2])
        chosen_drop = drop_style or random.Random(f"drop:{lane.id}:{bpm}:{shape}:{mood}").choice(DROP_STYLES)
        engine_caption = _native_engine_caption(
            genre=genre, bpm=bpm, groove=groove_variant or groove, timing=timing,
            voice_short=voice_short, sound=sound, textures=textures, mood=mood,
            story=story, special=special, energy_type=energy_type, shape=shape,
            mix_short=mix_short, players=players, subgenre=subgenre, key=key,
            drop_style=chosen_drop)
    else_drop = drop_style or random.Random(f"drop:{lane.id}:{bpm}:{shape}:{mood}").choice(DROP_STYLES)
    engine_caption = songbook.short(undistorted(engine_caption), ENGINE_CAPTION_MAX)
    return {"caption": caption, "engine_caption": engine_caption, "lyrics": structure(duration_s, textures, shape),
            "textures": [undistorted(t) for t in textures], "mood": undistorted(mood), "special": undistorted(special),
            "groove_variant": groove_variant, "drop_style": undistorted(else_drop)}


def describe(profile: Profile, brief: dict, platform: str = "youtube") -> dict:
    """Title, tags and post copy from the brief (re-run after the tempo is measured).

    All three are built in seo.py so the words a search can find - the lane's genre phrase,
    the tempo, the artist - sit in the title and the first two lines of every description.
    ``tags`` cannot reach YouTube through Buffer (its YoutubePostMetadata has no tags field);
    it is returned for the release notes and for any uploader that can set it.
    """
    from .seo import description, tags, youtube_title
    lane = profile.lane(brief["lane"])
    out = {"youtube_title": youtube_title(brief["title"], lane, int(brief["bpm"]), profile.artist["name"]),
           "tags": tags(profile, lane, int(brief["bpm"])),
           "description": description(profile, brief, platform),
           "description_short": description(profile, brief, "short"),
           "caption_instagram": description(profile, brief, "instagram")}
    return apply_overrides(out, brief.get("overrides") or {})


def apply_overrides(out: dict, ov: dict) -> dict:
    """What was typed on the Sync with Suno page wins: the YouTube title, the description (the
    Short and the Reel keep their own pointer lines) and the hashtags (the last line of each)."""
    if ov.get("youtube_title"):
        from .seo import genre_free_title
        out["youtube_title"] = genre_free_title(ov["youtube_title"].strip())
    if ov.get("description"):
        out["description"] = ov["description"].strip()[:4900]
    tags = " ".join(t if t.startswith("#") else f"#{t}" for t in str(ov.get("hashtags") or "").replace(",", " ").split())
    if tags:
        for k in ("description", "caption_instagram"):
            body = out[k].rstrip().rsplit("\n", 1)
            out[k] = (body[0] if body[-1].lstrip().startswith("#") else out[k].rstrip()) + "\n" + tags
        short = out["description_short"].rstrip().rsplit("\n", 1)
        short_tags = " ".join(dict.fromkeys([*tags.split()[:2], "#shorts"]))
        out["description_short"] = (short[0] if short[-1].lstrip().startswith("#") else out["description_short"]) + "\n" + short_tags
    return out


def _storyless(profile: Profile) -> frozenset[str]:
    """Songs whose club words hold no person or no change wait until story-rich songs are used."""
    from .producer import story                       # the producer reads the songbook, which the brief loads first
    return frozenset(s.id for s in songbook.load() if story.problems(story.words_for(s), s.title))


def _cinematic_ready() -> set[str]:
    """Songbook songs whose cinematic shots are all made on the Mac (empty anywhere else)."""
    try:
        from .cinematic import ready_ids
        return ready_ids()
    except Exception:  # noqa: BLE001 - a missing folder never stops a drop
        return set()
