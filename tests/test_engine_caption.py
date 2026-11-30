"""The engine reads a caption of at most 512 characters (ACE-Step 1.5 inference docs). The nine-layer
brief ran to 1,700, so the voice, the production and the arrangement sat past where the model was
trained to listen (found 2026-11-29 after Anchit: "need to really improve the quality of the song")."""
from anchor import brief as B, pipeline, songbook
from anchor.brief import make_brief
from anchor.config import load_profile
from anchor.music import AceStepCpp


def test_every_song_sends_the_engine_a_caption_it_can_read():
    p = load_profile()
    for lane in p.active_lanes:
        for s in songbook.load()[::8]:
            b = make_brief(p, "2026-11-30", [], 0, lane_id=lane.id, song=s)
            cap = b["engine_caption"]
            assert 150 <= len(cap) <= B.ENGINE_CAPTION_MAX == 512, (lane.id, s.id, len(cap))
            assert cap.startswith(lane.caption.rstrip(".")), (lane.id, cap)          # the genre and its sounds first
            assert f"{b['bpm']} BPM" in cap and "not boomy" in cap, (lane.id, cap)
            assert "two drops and a breakdown" in cap, (lane.id, cap)        # the sections reach the engine
            if lane.voice == "rap":
                assert "rap in short clipped bars" in cap, (lane.id, cap)
            else:
                assert "a few spoken lines and a chanted hook" in cap, (lane.id, cap)
            assert pipeline.preflight(p, b) == []


def test_the_engine_gets_the_short_caption_and_a_long_one_is_stopped_before_the_render():
    p = load_profile()
    b = make_brief(p, "2026-11-30", [], 0, lane_id="acidtechno", song=songbook.find("ribs-like-wings"))
    eng = AceStepCpp(bin_dir="x", models_dir="x", dit_model="m", lm_model=None)
    assert eng.request(b)["caption"] == b["engine_caption"] != b["caption"]
    assert any("engine prompt" in w for w in pipeline.preflight(p, {**b, "engine_caption": "x" * 600}))
