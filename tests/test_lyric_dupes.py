from types import SimpleNamespace

from anchor import lyric_dupes


SHEET = """[Verse]
Street lights spill across the marble floor
I trace the cracks beneath the kitchen door
Your empty shoes sit where the rain ran in
The morning comes and we begin again
[Chorus]
I leave a little space for you tonight"""


def test_renamed_human_take_with_section_and_case_changes_matches():
    newer = SHEET.replace("[Verse]", "[Verse 2]").upper().replace("FLOOR", "FLOOR!")
    prior = {"id": "1", "title": "Another title", "lyrics": SHEET}
    assert lyric_dupes.matching_lyrics(newer, [prior], exclude_id="2") == prior
    assert lyric_dupes.matching_lyrics(newer, [prior], exclude_id="1") is None


def test_a_common_short_refrain_alone_does_not_block_a_song():
    unrelated = "A paper boat crosses the river and slips below the bridge before dawn. " * 3
    unrelated += "I leave a little space for you tonight"
    assert lyric_dupes.matching_lyrics(SHEET, [{"lyrics": unrelated}]) is None


def test_review_hold_covers_numbered_takes():
    profile = SimpleNamespace(raw={"queue": {"review_hold_titles": ["Lucky Drawer"]}})
    assert lyric_dupes.review_held(profile, "A retitle", "Lucky Drawer (5)")
    assert not lyric_dupes.review_held(profile, "Lucky Umbrella")
