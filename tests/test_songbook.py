"""The songbook (Anchit, 2026-11-07): whole human songs, each used once, named by their hook."""
import random
from datetime import date, timedelta

from anchor import songbook
from anchor.brief import make_brief
from anchor.config import load_profile


def test_the_book_is_clean():
    songs = songbook.load()
    assert songbook.problems(songs) == []
    for g in songbook.GROUPS:
        assert sum(g in s.groups for s in songs) >= 8, g


def test_mantras_are_rare_and_only_psy():
    songs = songbook.load()
    psy = [s for s in songs if "psy" in s.groups]
    mantras = [s for s in songs if s.form == "mantra"]
    assert all("psy" in s.groups for s in mantras)
    assert len(mantras) * 4 <= len(psy)          # not every song is a shloka
    import re
    shloka = re.compile(r"\b(om|asato|purnam\w*|savitur|shanti|namah|mantra|shloka)\b", re.I)
    assert [s.title for s in songs if s.form != "mantra" and shloka.search(s.lyrics)] == []


def test_forms_vary():
    songs = songbook.load()
    assert len({s.form for s in songs}) >= 8
    assert len({s.voice for s in songs}) == len(songs)          # every song its own singer


def test_a_month_of_drops_never_repeats_a_song_or_a_form_back_to_back():
    songs = songbook.load()
    history: list[dict] = []
    groups = ["hardtech", "psy", "rap", "hiphop"]
    for i in range(36):
        g = groups[i % 4]
        s = songbook.pick(songs, g, random.Random(i), history, used_titles=[d["title"] for d in history])
        if s is None:
            break
        assert s.id not in {d["theme"] for d in history}
        if history:
            prev = songbook.find(history[0]["theme"])
            others = [x for x in songs if g in x.groups and x.id not in {d["theme"] for d in history}
                      and x.form != prev.form]
            if others:
                assert s.form != prev.form
        history.insert(0, {"theme": s.id, "title": s.title})
    assert len(history) >= 30


def test_a_misheard_title_moves_to_another_song():
    songs = songbook.load()
    first = songbook.pick(songs, "rap", random.Random(1), [])
    second = songbook.pick(songs, "rap", random.Random(1), [], avoid_titles=(first.title,))
    assert second is not None and second.id != first.id


def test_the_brief_sings_a_whole_songbook_song():
    p = load_profile()
    seen = []
    start = date(2026, 11, 8)
    history: list[dict] = []
    for i in range(6):
        b = make_brief(p, (start + timedelta(days=i)).isoformat(), history)
        song = songbook.find(b["theme"])
        assert song is not None, b["theme"]
        if b["arrangement"] == "club":
            # the chant lanes sing the club cut of the song (Anchit, 2026-11-15)
            from anchor import songbook_club
            assert b["title"] == song.title and b["lyrics"] == songbook_club.club_cut(song, b["genre_group"], b["shape"])
            assert ("tells it like it happened" if song.whole else "a chanted hook") in b["caption"]
        else:
            from anchor import songbook_club
            want = songbook_club.rap_cut(song) if b["genre_group"] in ("rap", "hiphop") else song.lyrics
            assert b["title"] == song.title and b["lyrics"] == want
            assert f"Vocals: {songbook.short(song.voice, 110)}" in b["caption"]
            assert b["duration_s"] >= songbook.length_s(song, 185, 215)
        assert b["model"] == song.model
        assert b["form"] == song.form and b["title"].lower() in b["lyrics"].lower()
        assert song.id not in seen
        seen.append(song.id)
        history.insert(0, {"id": b["id"], "date": b["date"], "title": b["title"], "lane": b["lane"],
                           "theme": b["theme"], "family": b["family"], "key": b["key"]})


def test_tags_are_bare_so_no_direction_gets_sung():
    for s in songbook.load():
        for line in s.lyrics.splitlines():
            if line.startswith("["):
                assert ":" not in line and "," not in line and len(line) < 16, (s.title, line)


def test_every_song_follows_its_model():
    """2026-11-08: built on Outrun Your Shadow (A) and Kindness Needs Truth (B), measured."""
    songs = songbook.load()
    assert {s.model for s in songs} == {"A", "B"}
    for s in songs:
        assert songbook.shape_problems(s) == [], s.title
    a = [s for s in songs if s.model == "A" and s.form != "vibe"]
    b = [s for s in songs if s.model == "B" and s.id not in songbook.RELEASED_BEFORE_MODELS and s.form != "mantra"]
    assert all(songbook.words(s) >= 200 for s in a) and all(songbook.words(s) >= 350 for s in b)


def test_a_long_song_gets_the_time_to_sing_it():
    songs = songbook.load()
    b = max(songs, key=songbook.words)
    assert songbook.length_s(b, 185, 215) > 215 and songbook.length_s(b, 185, 215) <= 300


def test_titles_sound_like_anchor_records():
    """Anchit, 2026-11-09: "still song themes and titles arent appropriate and logical"; rebuilt like
    his top songs (Project Mayhem, Signal Detected, Outrun Your Shadow): 1 to 4 words, the hook,
    never a question, a name or a household detail; one of eight universal theme families."""
    songs = [s for s in songbook.load() if s.id not in songbook.RELEASED_BEFORE_MODELS]
    for s in songs:
        assert songbook.title_problems(s) == [], (s.title, songbook.title_problems(s))
    assert {s.family for s in songs} == set(songbook.FAMILIES)
    bad = songbook.Song(id="x", title="Who's Got the Baby?", form="story", groups=("rap",), voice="v", about="a",
                        lyrics="[Hook]\nWho's got the baby?\n", model="A", family="ritual")
    assert len(songbook.title_problems(bad)) >= 3


def test_no_two_songs_in_a_row_share_a_theme_family():
    import random as _random
    songs = songbook.load()
    history: list[dict] = []
    for i in range(16):
        s = songbook.pick(songs, ["hardtech", "psy", "rap", "hiphop"][i % 4], _random.Random(i), history)
        if history:
            prev = songbook.find(history[0]["theme"])
            others = [x for x in songs if x.id not in {d["theme"] for d in history} and x.family != prev.family
                      and ["hardtech", "psy", "rap", "hiphop"][i % 4] in x.groups]
            if others:
                assert s.family != prev.family, (s.title, prev.title)
        history.insert(0, {"theme": s.id, "title": s.title})


def test_a_song_with_nobody_in_it_waits_until_the_others_are_used():
    """"Vault The Iron Gate" was picked twice on 2026-12-23: no I, you or we, and nobody could make it out."""
    from anchor import brief, config
    last = brief._storyless(config.load_profile())
    assert "vault-the-iron-gate" in last and "throw-me-the-morning" not in last
    songs, history = songbook.load(), []
    left = [s for s in songs if "hardtech" in s.groups]
    for i in range(len(left)):
        s = songbook.pick(songs, "hardtech", random.Random(i), history, last=last)
        history.insert(0, {"theme": s.id, "title": s.title})
    order = [d["theme"] in last for d in reversed(history)]
    assert any(order) and order == sorted(order)
