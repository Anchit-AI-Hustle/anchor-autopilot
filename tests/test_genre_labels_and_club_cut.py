"""Genre listings match the decided genres, and chant lanes sing a club cut.

Anchit, 2026-11-20: "songs generated and their genres listings must be correct as per the
genres decided". The decided genre of a song is its lane: the YouTube title, the description's
search line, the site and Jarvis all say the lane's own name, and the rest of the genre line
lists only the genres the lane is built from (artist/genres.toml), nothing borrowed.

Anchit, 2026-11-15: "all songs dont need to have constant lyrics throughout the song - that is
probably stopping the best acid techno and hard techno flows and even in the drops".
"""
import re

from anchor import genres, seo, songbook, songbook_club
from anchor.brief import make_brief
from anchor.config import load_profile

P = load_profile()
ACTIVE = [l for l in P.lanes if not l.retired and l.group]


def test_every_listing_says_the_lanes_own_genre():
    gs = genres.load()
    for lane in ACTIVE:
        phrases = [x.strip() for x in lane.genre_line.split(",")]
        assert phrases[0] == lane.name, (lane.id, phrases)
        allowed = {gs[g].name.lower() for g in genres.for_lane(P, lane.id)} | {"hardtek"}
        extra = [x for x in phrases[1:] if x.lower() not in allowed]
        assert not extra, f"{lane.id} lists genres it is not built from: {extra}"
        assert seo.youtube_title("Song", lane, 170, "ANCHOR") == "Song | ANCHOR"


def test_a_suno_song_is_listed_under_the_lane_it_is_filed_in():
    lane = P.lane(genres.classify("acid techno, psychedelic, 303, female vocals", 170))
    assert lane.genre_line.split(",")[0] == lane.name == "Psychedelic Acid"


def _club_song():
    return next(s for s in songbook.load() if "psy" in s.groups and s.form != "vibe" and songbook.words(s) > 300)


def test_the_club_cut_is_mostly_music():
    song = _club_song()
    sheet = songbook_club.club_cut(song, "psy")
    tags = re.findall(r"^\[([^\]]+)\]$", sheet, re.M)
    assert tags == ["Intro", "Verse", "Build-Up", "Drop", "Breakdown", "Build-Up", "Drop", "Outro"]
    words = songbook_club.sung_words(sheet)
    assert words <= 95 and words <= songbook.words(song) * 0.4, (words, songbook.words(song))
    # each drop carries one short shout, never a verse (an empty section can render as silence)
    drops = re.findall(r"\[Drop\]\n([^\[]*)", sheet)
    assert len(drops) == 2 and all(1 <= len(d.split()) <= 6 for d in drops), drops
    # the name the lyric check listens for is sung in the build-up
    build = re.search(r"\[Build-Up\]\n([^\[]*)", sheet).group(1).lower()
    assert any(w in build for w in songbook_club._title_words(song.title))


def _sung(text):
    return [x for x in text.splitlines() if x.strip() and not x.startswith("[")]


def _flat(text):
    return " ".join(re.findall(r"[a-z']+", text.lower()))


def test_every_club_cut_tells_the_songs_story_in_its_own_lines():
    """Anchit, 2026-11-30: "no logic in the song themes and song lyrics". The chants-only cut sang
    the title five times and one loose phrase under a description that promised a story. Every
    line is now the writer's, whole, in the order the story runs: scene, hook, turn, last hook."""
    for song in songbook.load():
        if song.whole or not set(song.groups) & {"hardtech", "psy"}:
            continue                        # a whole song is sung as written: the test below
        sheet = songbook_club.club_cut(song, "hardtech")
        whole = _flat(song.lyrics + " " + song.title)
        secs = dict()
        for tag, body in re.findall(r"^\[([^\]]+)\]\n((?:(?!\[).*\n?)*)", sheet, re.M):
            secs.setdefault(tag, []).append(body)
        # the intro is music; one line sets the scene; the breakdown is the turn
        assert sheet.startswith("[Intro]\n\n[Verse]\n"), song.id
        assert _sung(secs["Verse"][0]) and _sung(secs["Breakdown"][0]), song.id
        # nothing is sung that the writer did not write, and no sentence is cut off: each section's
        # words are found in the song as one unbroken run
        for tag in ("Verse", "Breakdown"):
            assert _flat(secs[tag][0]) in whole, (song.id, tag, secs[tag][0])
        for body in secs["Build-Up"]:
            for line in _sung(body):
                assert _flat(line) in whole, (song.id, line)
        assert 20 <= songbook_club.sung_words(sheet) <= 95, (song.id, songbook_club.sung_words(sheet))
        voice = songbook_club.club_vocals_line(song)
        assert voice.startswith(("Vocals: male voice, natural English,", "Vocals: female voice, natural English,"))
        assert "a chanted hook" in voice and "every word clear" in voice


def test_a_song_written_as_a_short_story_reaches_the_singer_whole():
    """Anchit, 2026-12-26: "it doesn't relate with human emotions". I Came Alone was cut from 136
    words to 18 on its way to the singer, and the stranger with the water was never sung."""
    from anchor.pipeline import preflight
    told = [s for s in songbook.load() if s.whole]
    assert {"i-came-alone", "i-did-okay"} <= {s.id for s in told}
    for song in told:
        for shape in ("classic", "early", "peak", "twice"):
            assert _sung(songbook_club.club_cut(song, "hardtech", shape)) == _sung(song.lyrics), (song.id, shape)
        assert songbook_club.sung_words(song.lyrics) <= songbook_club.WHOLE_MAX_WORDS, song.id
        drops = re.findall(r"\[Drop\]\n([^\[]*)", song.lyrics)
        assert len(drops) == 2 and all(1 <= len(d.split()) <= 6 for d in drops), song.id
        brief = make_brief(P, "2026-12-27", [], 0, song=song, lane_id=next(x.id for x in P.lanes if x.group == "hardtech"))
        assert brief["theme"] == song.id and brief["arrangement"] == "club"
        assert "a chanted hook" not in brief["caption"] and "tells it like it happened" in brief["caption"]
        assert not [w for w in preflight(P, brief) if "sung words" in w or "prompt" in w]


def test_the_last_hook_is_the_one_where_the_words_have_changed():
    song = songbook.find("talk-is-smoke")
    sheet = songbook_club.club_cut(song, "hardtech")
    assert sheet.index("Talk is smoke, and I'm choking on mine") < sheet.index("I point at the smoke") \
        < sheet.index("Talk is smoke, so I'm lighting the fire")
    assert "[Drop]\nLess talk" in sheet and sheet.rstrip().endswith("[Outro]\nGo")


def test_an_argument_keeps_both_voices_and_a_last_verse_its_ending():
    """Hinges Give Way sang only "He said" and Move Before Thunder only what Doubt says: neither
    got its answer, and the story's ending (the last lines of the last verse) was never sung."""
    cut = songbook_club.rap_cut(songbook.find("hinges-give-way"))
    v1 = cut.split("[Verse 1]\n")[1].split("\n\n")[0]
    assert "He said" in v1 and "She said" in v1
    v2 = cut.split("[Verse 2]\n")[1].split("\n\n")[0]
    assert "the hinges gave way" in v2 and "we ran" in v2
    lines = ["Doubt says, \"Wait\"", "and waits some more", "I say, \"No\"", "and I go"]
    assert songbook_club.story_lines(lines) == [lines[0], lines[2]]
    assert songbook_club.story_lines(lines, closing=True) == lines[-2:]


def test_a_long_line_breaks_before_a_joining_word():
    bars = songbook_club.short_lines("I would rather be lost with the sky on my head than be found in a house all alone")
    assert len(bars) == 3 and bars[0] == "I would rather be lost", bars
    assert all(b.split()[0] in songbook_club.BREAK_BEFORE for b in bars[1:]), bars
    assert max(songbook.syllables(b) for b in bars) <= 10 and " ".join(bars).startswith("I would rather be lost with the sky"), bars


def test_chant_lanes_get_the_club_cut_and_rap_keeps_its_verses():
    seen = {}
    for i in range(60):
        b = make_brief(P, f"2026-12-{1 + i // 5:02d}" + (f"-{i % 5}" if i % 5 > 1 else ""), [], 0)
        if b["arrangement"] in ("club", "song"):
            seen.setdefault(b["genre_group"], set()).add(b["arrangement"])
            if b["arrangement"] == "club":
                assert ("tells it like it happened" if songbook.find(b["theme"]).whole else "a chanted hook") in b["caption"] and "drops instrumental" in b["caption"]
                assert len(b["caption"]) < 1700
    for g in ("hardtech", "psy"):
        if g in seen:
            assert seen[g] == {"club"}, seen
    for g in ("rap", "hiphop"):
        if g in seen:
            assert seen[g] == {"song"}, seen


def test_rap_songs_are_built_like_outrun_your_shadow():
    """Anchit, 2026-11-20: "songs like outrun your shadow with better drops": two drops that are
    music with one short chant, never two drops in a row. Since 2026-11-29 every verse is short
    bars (one line a bar, eight a verse): Move Before Thunder's 15 to 20 word lines came out at
    7.5 syllables a second."""
    rap = [s for s in songbook.load() if set(s.groups) & {"rap", "hiphop"}]
    assert rap
    for s in rap:
        cut = songbook_club.rap_cut(s)
        tags = re.findall(r"^\[([^\]]+)\]$", cut, re.M)
        assert tags.count("Drop") == 2, (s.title, tags)
        assert not any(a == b == "Drop" for a, b in zip(tags, tags[1:])), (s.title, tags)
        for d in re.findall(r"\[Drop\]\n([^\[]*)", cut):
            assert 1 <= len(d.split()) <= 6, (s.title, d)
        for tag, lines in songbook.sections(cut):
            assert all(songbook.syllables(ln) <= 10 for ln in lines), (s.title, tag, lines)
            if tag.lower().startswith("verse"):
                assert 1 <= len(lines) <= 12, (s.title, tag, len(lines))
            # no bar ends on a joining word, unless the song's own clause ends there
            hanging = [ln for ln in lines if len(ln.split()) > 2 and ln.split()[-1].lower() in {"a", "an", "and", "the", "with", "of", "but", "or", "my", "your", "our", "their"}
                       and not re.search(re.escape(ln) + r"[,.;:!?]", s.lyrics)]
            assert not hanging, (s.title, hanging)
        # every verse opens on its own first words; the last one gives its ending, where the story lands
        verses = [lines for tag, lines in songbook.sections(s.lyrics) if tag.startswith("verse") and lines]
        for i, lines in enumerate(verses):
            line = lines[-1] if len(verses) > 1 and i == len(verses) - 1 else lines[0]
            assert " ".join(line.split()[:2]).rstrip(",") in cut, (s.title, line)


def test_every_rap_shape_keeps_every_verse():
    for s in [s for s in songbook.load() if set(s.groups) & {"rap", "hiphop"}][:12]:
        n = sum(1 for tag, lines in songbook.sections(s.lyrics) if tag.startswith("verse") and lines)
        for shape in ("classic", "early", "peak", "twice"):
            cut = songbook_club.rap_cut(s, shape)
            assert cut.count("[Verse") == n, (s.id, shape)
