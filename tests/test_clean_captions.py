"""Anchit, 2026-12-23: "songs sound too distorted" and "ensure mixes with indian classical instruments on
hard techno, acid and similar beats and drops". With [music.producer] off, the model makes the whole
song from words, so the words have to carry both."""
import random
import re

import pytest

from anchor import brief
from anchor.config import load_profile

PROFILE = load_profile()
DIRT = re.compile(r"distort|overdriv|scream|saturat|clipped|screech", re.I)


@pytest.mark.parametrize("lane", PROFILE.lanes, ids=lambda x: x.id)
def test_no_song_is_asked_for_distortion_and_hard_lanes_get_their_players(lane):
    for seed in range(6):
        r = random.Random(seed)
        out = brief.compose_style(PROFILE, lane, r, bpm=lane.bpm[0], duration_s=190, sound=brief.pick_palette(PROFILE, r, [], group=lane.group or "", lane=lane))
        assert not DIRT.search(out["caption"]) and not DIRT.search(out["engine_caption"]), out["engine_caption"]
        assert len(out["engine_caption"]) <= brief.ENGINE_CAPTION_MAX
        indian = bool(re.search(r"sitar|tabla|bansuri", out["engine_caption"]))
        assert indian == (lane.group != "hiphop" and lane.bpm[0] >= 120), out["engine_caption"]


@pytest.mark.parametrize("said,heard", (
    ("a hook the crowd screams back", "a hook the crowd sings back"), ("the acid screaming louder every drop", "the acid soaring louder every drop"),
    ("controlled saturation", "controlled warmth"), ("a two-bar screech answers the chant", "a two-bar stab answers the chant"),
    ("heavy distorted rawstyle kick", "heavy deep rawstyle kick"), ("zaag-distorted gated kick bass", "zaag gated kick bass")))
def test_what_is_left_still_reads(said, heard):
    assert brief.undistorted(said) == heard


def test_a_major_song_is_never_given_a_minor_raga():
    from anchor.producer import india
    lane = next(x for x in PROFILE.lanes if x.group == "hardtech")
    for key, minor in (("C major", True), ("A minor", False)):
        wrong = [k.title() for k, v in india.RAGAS.items() if v["minor"] == minor]
        for seed in range(60):
            out = brief.compose_style(PROFILE, lane, random.Random(seed), bpm=150, duration_s=190, key=key)
            assert not any(w in out["caption"].split() for w in wrong)


def test_the_story_and_the_moment_survive_the_players():
    lost = 0
    for lane in PROFILE.lanes:
        for seed in range(6):
            r = random.Random(seed)
            out = brief.compose_style(PROFILE, lane, r, bpm=lane.bpm[0], duration_s=190, story="a man leaves home at dawn and never looks back",
                                      sound=brief.pick_palette(PROFILE, r, [], group=lane.group or "", lane=lane))["engine_caption"]
            assert "Mood:" in out and "Energy arc" in out
            lost += lane.voice != "rap" and "Story:" not in out
    assert lost == 0


def test_our_own_copy_does_not_promise_distortion():
    from anchor import copy
    assert not [v for v in copy.OPENERS.values() if DIRT.search(v)]
