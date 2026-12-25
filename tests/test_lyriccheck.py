"""A song sings its lyrics, never its production notes (Anchit, 2026-10-26)."""
import pytest

from anchor import lyriccheck
from anchor.brief import make_brief
from anchor.config import load_profile
from anchor.music import structure

# what faster-whisper (small) heard on the released records, 2026-10-26
HEARD_TRANSMIT_PRESSURE = (
    "Close your eyes. Pressurizing bar-by-bar rap verse Compton flow on the beat Counted in eight bars then "
    "the roof flies Transmit pressure Hands up, hands up For eight to sixteen bars Sirens behind the hook "
    "alone over a health cord The room drops away A playful tease of the hook rap verse Layed back flow over "
    "the groove Lights going green in the crowd")
HEARD_ELASTIC_ORBIT = ("We fly tonight. So fully over 8 to 16 bars, Reverse Whisper echoes alone over a held chord. "
                       "The room drops away a playful tease of the hook. Follow the light.")


def test_the_released_records_that_sang_their_notes_are_caught():
    tp = lyriccheck.sung_notes(HEARD_TRANSMIT_PRESSURE, None)
    assert any("eight to sixteen bars" in n for n in tp) and any("playful tease of the hook" in n for n in tp)
    assert any("flow over the groove" in n for n in tp) and any("flow on the beat" in n for n in tp)
    eo = lyriccheck.sung_notes(HEARD_ELASTIC_ORBIT, None)
    assert any("eight to sixteen bars" in n for n in eo), "the recogniser writes numbers as digits"
    assert any("held chord the room drops away" in n for n in eo)


def test_a_song_that_sings_only_its_words_passes():
    heard = "Close your eyes. Counted in eight bars then the roof flies. Transmit pressure, hands up, hands up."
    assert lyriccheck.sung_notes(heard, None) == []
    # a written line may share words with a note: what was written is always allowed
    sheet = "[Verse]\nwe came for the drop and the room drops away\n\n[Drop]\nGO! GO!"
    assert lyriccheck.sung_notes("we came for the drop and the room drops away", sheet) == []


def test_no_sheet_carries_a_direction_any_more():
    """The cause: directions inside the tags. Every sheet the robot writes is bare tags + words."""
    p = load_profile()
    vocab = lyriccheck.note_vocabulary()
    for i in range(1, 29):
        b = make_brief(p, f"2026-11-{i:02d}", [])
        for line in b["lyrics"].splitlines():
            if line.startswith("["):
                assert " - " not in line and "," not in line and len(line) < 16, line
        sung = " ".join(lyriccheck.sung_lines(b["lyrics"]))
        assert lyriccheck.sung_notes(sung, None, vocab) == [], f"{b['id']}: a written line reads like a note"
    for seconds in (60, 150, 245):
        assert all(len(t) < 16 for t in structure(seconds).splitlines())


def test_the_check_is_off_in_tests_and_reports_when_it_cannot_listen(monkeypatch, tmp_path):
    assert not lyriccheck.enabled()
    monkeypatch.setattr(lyriccheck, "hear", lambda *a, **k: None)
    assert lyriccheck.check(tmp_path / "x.wav", "[Intro]\nhi") == {"heard": None, "notes": [], "misheard": [], "checked": False}


@pytest.mark.slow
def test_a_take_that_sings_its_notes_is_made_again_and_never_shipped(fast_profile, site_dir, tmp_path, monkeypatch):
    from anchor import pipeline
    from anchor.music import FixtureEngine

    class Engine(FixtureEngine):           # a real engine's name, so the take is listened to
        name = "acestep_cpp"

    monkeypatch.setattr(pipeline, "get_engine", lambda *a, **k: Engine())
    monkeypatch.setattr("anchor.gapfill.mend_file", lambda path, bpm, out=None: (path, []))
    monkeypatch.setattr(lyriccheck, "enabled", lambda: True)
    heard = iter([{"heard": "for eight to sixteen bars", "notes": ["for eight to sixteen bars"], "checked": True, "coverage": 0.0},
                  {"heard": "close your eyes", "notes": [], "checked": True, "coverage": 0.9}])
    monkeypatch.setattr(lyriccheck, "check", lambda *a, **k: next(heard))
    cat = site_dir / "data" / "catalog.json"
    meta = pipeline.make(fast_profile, "2026-11-02", tmp_path / "d", art_mode="procedural", catalog_path=cat,
                         queue_dir=tmp_path / "q", use_queue=False, retries=1)
    first = meta["qc"]["attempts"][0]
    assert not first["ok"] and any("sings production notes" in f for f in first["fail"])
    assert meta["qc"]["attempts"][-1]["ok"]

    monkeypatch.setattr(lyriccheck, "check",
                        lambda *a, **k: {"heard": "rap verse", "notes": ["rap verse laid back flow"], "checked": True})
    with pytest.raises(pipeline.QualityError):
        pipeline.make(fast_profile, "2026-11-03", tmp_path / "e", art_mode="procedural", catalog_path=cat,
                      queue_dir=tmp_path / "q", use_queue=False, retries=1)


def test_a_song_rendered_before_the_check_is_held_unless_verified(tmp_path, monkeypatch):
    import json
    from anchor.__main__ import main
    old = tmp_path / "build" / "2026-10-26-3"
    old.mkdir(parents=True)
    (old / "meta.json").write_text(json.dumps({"brief": {"id": "2026-10-26-3"}, "qc": {"attempts": [{"attempt": 0}]}}))
    ok = tmp_path / "build" / "2026-10-26-4"
    ok.mkdir(parents=True)
    (ok / "meta.json").write_text(json.dumps({"brief": {"id": "2026-10-26-4"}, "qc": {"attempts": [{"attempt": 0}]}}))
    new = tmp_path / "build" / "2026-10-27"
    new.mkdir(parents=True)
    (new / "meta.json").write_text(json.dumps({"brief": {"id": "2026-10-27"}, "qc": {"attempts": [{"attempt": 0, "heard": "hi"}]}}))
    verified = tmp_path / "v.json"
    verified.write_text(json.dumps({"ids": ["2026-10-26-4"]}))
    assert lyriccheck.unchecked(old, verified) and not lyriccheck.unchecked(ok, verified)
    assert not lyriccheck.unchecked(new, verified), "a take made with the check is never held by this"
    assert not lyriccheck.unchecked(tmp_path / "build" / "none", verified), "no build: nothing to hold"
    # the publish loop asks has-drop; a held song reads as 'do not post'
    cat = tmp_path / "catalog.json"
    cat.write_text(json.dumps({"drops": []}))
    monkeypatch.setattr("anchor.__main__.CATALOG_PATH", cat, raising=False)
    monkeypatch.setattr(lyriccheck, "VERIFIED", verified)
    monkeypatch.chdir(tmp_path)
    import io, contextlib
    for drop_id, want in (("2026-10-26-3", "yes"), ("2026-10-26-4", "no"), ("2026-10-27", "no")):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main(["has-drop", "--date", drop_id])
        assert out.getvalue().strip() == want, drop_id


def test_the_shipped_verified_list_holds_the_songs_that_sang_their_notes():
    import json
    v = json.loads(lyriccheck.VERIFIED.read_text())
    assert "2026-10-26-4" in v["ids"] and not set(v["held"]) & set(v["ids"])


def test_a_title_sung_wrong_is_caught_and_a_title_sung_right_passes():
    """Anchit, 2026-10-30: "kinetic", "carbon" were pronounced wrong. The title is chanted many
    times; a word the recogniser never hears as itself was not sung as standard English."""
    wrong = "Close your eyes. Kee-neh-tick car-bee-on, hands up. Kinny tech car rubin, hands up."
    assert lyriccheck.misheard_title(wrong, "Kinetic Carbon") == ["kinetic", "carbon"]
    right = "Close your eyes. Kinetic carbon, hands up. Kinetic carbon!"
    assert lyriccheck.misheard_title(right, "Kinetic Carbon") == []
    assert lyriccheck.misheard_title("friction prism friction prism", "Friction Prism") == []
    assert lyriccheck.misheard_title("anything", "Go Up") == [], "words under four letters are not judged"
    assert lyriccheck.misheard_title("over drive overdrive", "Overdrive") == [], "a word split in two still counts"


def test_the_title_is_only_judged_when_the_sheet_sings_it(monkeypatch, tmp_path):
    monkeypatch.setattr(lyriccheck, "hear", lambda *a, **k: "kee neh tick hands up")
    sheet = "[Drop]\nKinetic Carbon\nhands up"
    assert lyriccheck.check(tmp_path / "x.wav", sheet, "Kinetic Carbon")["misheard"] == ["kinetic", "carbon"]
    assert lyriccheck.check(tmp_path / "x.wav", None, "Kinetic Carbon")["misheard"] == [], "unknown sheet (a queued song)"


# faster-whisper small, no title hint, on the released masters (2026-10-30)
HEARD_KINETIC_CARBON = ("Breathe it in. Never stop moving, never stop moving. Kinetic carbon Kinetic carbon Ay Ay Ay "
                        "Never stop movin' Kinetic carbon Kinetic carbon Carbon Kinetic Carbon Kinetic Carbon Kinetic "
                        "carbon Kinetic carbon Kinected carbon, Kinected carbon Kinected carbon, kinected carbon Feel the acid.")
HEARD_PISTON_VOLTAGE = ("Let it melt Breathe it in, breathe it in Pistons, voltage, piston, voltage Pistons, voltage, "
                        "piston, voltage Go! Breathe it in. Go! Piston voltage, piston voltage Go! Let it melt.")
HEARD_COMMAND_VORTEX = ("Bounce on board, check, come on board, check, bounce, bounce, bounce, bounce Let it be taxed "
                        "When I go for a text Bounce on, bounce on, run, run, bounce on Let it boot text Close your eyes.")


def test_the_released_songs_that_sang_their_title_wrong_are_caught():
    assert lyriccheck.misheard_title(HEARD_KINETIC_CARBON, "Kinetic Carbon") == ["kinetic"], "4 of 13 were 'kinected'"
    assert lyriccheck.misheard_title(HEARD_COMMAND_VORTEX, "Command Vortex") == ["command", "vortex"]
    assert lyriccheck.misheard_title(HEARD_PISTON_VOLTAGE, "Piston Voltage") == [], "sung right, plurals and all"


def test_a_whole_song_is_not_held_for_everyday_words_or_its_own_lyrics():
    """2026-11-07: songbook songs were held for "your", "three" and "window, down, brother"."""
    sheet = "[Chorus]\nWindow down, brother, let the road say it\nThe windows fog, the brothers wait\n\n[Drop]\n"
    heard = "window down brother let the road say it the windows fog the brothers wait window down brother"
    assert lyriccheck.misheard_title(heard, "Window Down, Brother", sheet=sheet) == []
    assert lyriccheck.misheard_title("keep your three wishes", "Your Three Wishes") == []
    # a rare word sung wrong is still caught
    assert lyriccheck.misheard_title("lanyard lanyard lanyerd lanyerd lanyerd", "Keep Your Lanyard") == ["lanyard"]


def test_a_plural_title_heard_singular_is_sung_right():
    """2026-11-08: "Three Coffees In" was held because the singer was heard as "coffee"."""
    assert lyriccheck.misheard_title("three coffee in three coffees in three coffee in", "Three Coffees In") == []


def test_a_take_is_heard_against_its_written_words():
    """Anchit, 2026-11-30: "ensure each output is listened to and tested itself". The rendered test of
    Talk Is Smoke: 41 of 57 written words heard; the version that went out: none."""
    sheet = ("[Verse]\nHow long can you stand\nby the fire door building a life out of air?\n\n[Build-Up]\n"
             "Talk is smoke, and I'm choking on mine\n\n[Drop]\nLess talk\n\n[Breakdown]\nWhen they ask how I did it\n"
             "I point at the smoke\nand I walk to the front of the floor\n\n[Build-Up]\nTalk is smoke, so I'm lighting the fire\n")
    heard = ("You stand by the fire, door building a life out of air. Dark is smoke and I'm choking on mine. Less talk, "
             "point at the smoke, and I walk to the front of the floor. Smoke so I'm lighting the fire.")
    assert lyriccheck.coverage(heard, sheet) >= 0.7
    assert lyriccheck.coverage("", sheet) == 0.0 and lyriccheck.coverage("yeah yeah oh", sheet) < lyriccheck.COVERAGE_MIN
    # a sheet of a few shouts is not judged
    assert lyriccheck.coverage("anything", "[Drop]\nGo now\n") is None


def test_a_take_whose_words_cannot_be_made_out_is_made_again():
    from pathlib import Path
    from anchor import pipeline
    src = Path(pipeline.__file__).read_text()
    assert "cover < lyriccheck.COVERAGE_MIN" in src and "the words cannot be made out" in src
    assert "the words cannot be made out" in src
    assert "the words cannot be made out" in pipeline.NEVER_SHIP
    held = {"fails": ["the words cannot be made out: coverage 0.1"], "gate_fails": None,
            "mastered": None, "score": 0.0, "attempt": 1}
    assert pipeline.pick_best_held([held]) is None, "lyric failures are never rescued as near misses"



def test_has_drop_skips_qc_held_but_not_valid_unpublished_songs(monkeypatch, tmp_path):
    import contextlib
    import io
    import json
    from anchor.__main__ import main

    cat = tmp_path / "catalog.json"
    common = {
        "audio_url": "https://example.com/audio.mp3",
        "video_url": "https://example.com/short.mp4",
        "duration_s": 180,
        "arrangement": "instrumental",
        "engine": {"name": "acestep_cpp", "model": "acestep-v15-xl-Q8_0.gguf"},
    }
    bad = {
        **common, "id": "2026-12-17-2", "status": "made",
        "qc": {"passing_takes": 0, "required_passing_takes": 3, "attempt_count": 0},
    }
    good = {
        **common, "id": "2026-12-17-3", "status": "made",
        "qc": {"passing_takes": 3, "required_passing_takes": 3, "attempt_count": 3},
    }
    cat.write_text(json.dumps({"drops": [bad, good]}))
    monkeypatch.setattr("anchor.__main__.CATALOG_PATH", cat, raising=False)
    monkeypatch.setattr(lyriccheck, "VERIFIED", tmp_path / "verified.json")
    monkeypatch.chdir(tmp_path)

    for drop_id, expected in (("2026-12-17-2", "yes"), ("2026-12-17-3", "no")):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main(["has-drop", "--date", drop_id])
        assert out.getvalue().strip() == expected


def test_a_dropped_g_is_the_word_sung_right():
    """Rehearsals of 2026-12-23: "leaving the shoreline" sung three times over, heard as "leave in"."""
    lost = lambda heard, title: lyriccheck.misheard_title(heard, title, min_exact=0.4)      # noqa: E731
    assert lost("leave in the shoreline leave in the shoreline we're gone", "Leaving The Shoreline") == []
    assert lost("walkin out of winter walkin' out of winter", "Walking Out Of Winter") == []
    assert lost("leave it your life leave it your life the shoreline", "Leaving The Shoreline") == ["leaving"]
    assert lost("leave the shoreline leave the shoreline", "Leaving The Shoreline") == ["leaving"]


def _record(model="acestep-v15-xl-base-Q8_0.gguf", **qc):
    """A sung record that passed every check, as its meta.json and as its catalogue row."""
    take = {"attempt": 0, "ok": True, "chosen": True, "song_gate": {"verdict": "PASS"},
            "nearest_audio": {"envelope": 0.1, "sequence": 0.1},
            "lyric_check": {"checked": True, "coverage": 0.7, "notes": [], "misheard": []}}
    meta = {"brief": {"duration_s": 190}, "engine": {"engine": "acestep_cpp", "model": model},
            "qc": {"passing_takes": 1, "required_passing_takes": 1, "attempts": [take]} | qc}
    row = {"duration_s": 190, "engine": {"name": "acestep_cpp", "model": model},
           "qc": {"passing_takes": 1, "required_passing_takes": 1, "attempt_count": 1, "lyric_checked": True,
                  "lyric_coverage": 0.7} | {k: v for k, v in qc.items() if k != "attempts"}}
    from anchor import pipeline
    return pipeline.release_blockers(meta), pipeline.catalog_release_blockers(row)


def test_one_take_that_passes_every_check_posts_by_itself():
    """Anchit, 2026-12-23, asked how many takes must pass: "One good take, post by itself"."""
    assert _record() == ([], [])
    assert _record(model="acestep-v15-base-Q8_0.gguf") == ([], []), "optimised CPU 2B base producer model is approved"
    assert _record(model="acestep-v15-sft-Q8_0.gguf") == ([], []), "optimised CPU 2B SFT model is approved"
    assert all(_record(passing_takes=1, required_passing_takes=3)), "a renderer set to compare three still has to"
    assert all(_record(model="acestep-v15-turbo-Q8_0.gguf")), "distilled turbo model (guidance 1.0) stays held"


def test_a_take_that_failed_never_posts():
    bad = {"attempt": 0, "ok": False, "chosen": True, "song_gate": {"verdict": "PASS"},
           "lyric_check": {"checked": True, "coverage": 0.7, "notes": [], "misheard": []}}
    full, row = _record(passing_takes=0, attempts=[bad])
    assert "selected take did not pass QC" in full and any("0 passing" in b for b in full) and any("0 passing" in b for b in row)


def test_the_cloud_gpu_stops_at_its_first_good_take(monkeypatch):
    from anchor import config, music
    monkeypatch.delenv("ANCHOR_BEST_OF", raising=False)
    assert music.renderer_settings(config.load_profile().music, "cloud_gpu")["best_of"] == 1


def test_a_title_of_everyday_words_has_to_be_heard_whole():
    lost = lyriccheck.misheard_title
    assert lost("give back my father give back my father I had my fire", "Give Back My Fire") == ["give back my fire"]
    assert lost("so give back my fire", "Give Back My Fire") == []


def test_a_short_word_is_not_another_word_that_lost_its_g():
    assert lyriccheck.misheard_title("sin for me sin for me", "Sing For Me") == ["sing"]
    assert lyriccheck.misheard_title("berry the old me berry the old me", "Bury The Old Me") == []


def test_a_repair_never_delivers_a_song_its_checks_refused():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("backfill", Path(__file__).parents[1] / "scripts/backfill_deliveries.py")
    backfill = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backfill)
    small = {"status": "made", "duration_s": 190, "engine": {"name": "acestep_cpp", "model": "acestep-v15-base"}, "qc": {}}
    assert backfill.held_back({"status": "held"}) and backfill.held_back({"status": "rejected"}) and backfill.held_back(small)
    assert not backfill.held_back({"status": "published"})
