"""The hard song gate and the best of several takes (Anchit, 2026-10-24 and 2026-10-29: songs
were low quality; only songs that measure like real songs go out, and the Mac GPU renders
several takes so the best one ships)."""
import json
import time
from pathlib import Path

import numpy as np
import pytest

from anchor import pipeline, songgate
from anchor.audio import SR, decode, trim_tail
from anchor.music import FixtureEngine, renderer_settings, synth_techno, write_wav

# Anchit's own Suno songs measure between these (the gate's REFERENCE), so a take that sits
# inside them passes every check
SUNO_LIKE = {"duration_s": 210.0, "noise_score": 0.03, "melody_share": 0.85, "sound_movement": 0.2,
             "loud_quiet_range_db": 9.0, "most_different_parts": -0.4, "section_changes": 10, "silent_tail_s": 0.5,
             "silence_holes": 0, "breaks": 1, "low_end_share": 0.72, "low_end_crest": 2.4,
             "squared_peaks_pct": 0.12, "punch_db": 8.8}


def test_the_limits_are_the_publish_checks_own():
    """Same numbers as the publish check's script (Project doc claude/anchor-song-gate.py), so the
    robot and the check that watches it can never disagree about a file."""
    assert {k: v[:2] for k, v in songgate.CHECKS.items()} == {
        "noise_score": ("max", 0.0462), "melody_share": ("min", 0.7937), "sound_movement": ("min", 0.1296),
        "loud_quiet_range_db": ("min", 6.76), "most_different_parts": ("max", -0.2545),
        "section_changes": ("min", 7.1), "silent_tail_s": ("max", 3.0),
        "silence_holes": ("max", 0), "breaks": ("max", 4),
        "low_end_share": ("min", 0.62), "low_end_crest": ("max", 2.72),
        # Anchit, 2026-12-23, "too distorted": ours alone, stricter than the publish check and never looser
        "squared_peaks_pct": ("max", 0.33), "punch_db": ("min", 8.05)}


def test_a_song_like_take_passes_and_each_miss_is_named():
    assert songgate.judge(SUNO_LIKE) == []
    # what the five songs of 2026-10-27 missed on (the publish check, 2026-10-28)
    misses = {**SUNO_LIKE, "melody_share": 0.643, "noise_score": 0.053, "silent_tail_s": 5.7}
    fails = songgate.judge(misses)
    assert [f["check"] for f in fails] == ["noise_score", "melody_share", "silent_tail_s"]
    lines = songgate.reasons({"fails": fails})
    assert lines[1] == "too little melody and harmony under the drums (melody_share 0.643, limit 0.7937)"
    assert lines[2] == "ends in dead air (silent_tail_s 5.7 s, limit 3.0)"


def test_the_score_ranks_takes_by_how_far_inside_the_limits_they_sit():
    better = {**SUNO_LIKE, "melody_share": 0.9, "section_changes": 14}
    assert songgate.score(better) > songgate.score(SUNO_LIKE) > 0
    assert songgate.score({**SUNO_LIKE, "melody_share": 0.643}) < songgate.score(SUNO_LIKE)
    assert songgate.score({}) == 0.0


def test_the_gate_is_on_unless_switched_off(monkeypatch):
    assert songgate.enabled() is False, "the tests run it off (conftest)"
    monkeypatch.delenv("ANCHOR_SONG_GATE")
    assert songgate.enabled() is True


def _wav(path: Path, audio: np.ndarray) -> Path:
    write_wav(path, audio)
    return path


def test_dead_air_after_the_music_is_cut(tmp_path):
    """Lucid Tremor (2026-10-27-4) ended in 5.7 s of silence, Catapult Hammer in 3.4 s."""
    music = synth_techno(12.0, 165, 3)
    f = _wav(tmp_path / "padded.wav", np.vstack([music, np.zeros((6 * SR, 2))]))
    cut = trim_tail(f)
    assert 5.0 < cut < 6.0
    left = decode(f)
    assert abs(len(left) / SR - 12.4) < 0.3, "the music and 0.4 s after it stay"
    assert np.abs(left[-200:]).max() < 1e-3, "and it fades out, no click"


def test_a_track_that_plays_to_the_end_is_left_alone(tmp_path):
    f = _wav(tmp_path / "full.wav", synth_techno(12.0, 165, 4))
    before = f.read_bytes()
    assert trim_tail(f) == 0.0 and f.read_bytes() == before


def _verdict(measures):
    fails = songgate.judge(measures)
    return {"verdict": "FAIL" if fails else "PASS", "measures": measures, "fails": fails}


def _fail(*_, **__):
    return _verdict(dict(SUNO_LIKE, melody_share=0.62))


def _gate_on(monkeypatch):
    """The gate's verdicts come from the test; the fixture engine then counts as a real engine.
    These tests watch the gate itself, so a slot with no passing take stays held here
    (tests/test_every_song_published.py covers publishing the best held take)."""
    monkeypatch.setenv("ANCHOR_SONG_GATE", "1")
    monkeypatch.setenv("ANCHOR_SHIP_BEST_HELD", "0")


def test_no_take_passing_holds_the_slot_and_ships_nothing(fast_profile, site_dir, tmp_path, monkeypatch):
    _gate_on(monkeypatch)
    monkeypatch.setattr(pipeline, "gate_take", _fail)
    out = tmp_path / "drop"
    with pytest.raises(pipeline.SongGateHeld) as held:
        pipeline.make(fast_profile, "2026-10-25", out, engine_name="fixture", art_mode="procedural",
                      catalog_path=site_dir / "data" / "catalog.json", retries=1)
    tries = held.value.attempts
    assert [a["attempt"] for a in tries] == [0, 1], "every take the job had time for was tried"
    assert len({a["seed"] for a in tries}) == 2, "each try is a new seed, not the same take again"
    assert all(a["song_gate"]["verdict"] == "FAIL" and not a["ok"] for a in tries)
    assert "too little melody and harmony under the drums" in tries[0]["song_gate"]["fails"][0]
    assert not (out / "meta.json").exists() and not list(out.glob("*.mp4")), "nothing was rendered"


@pytest.mark.slow
def test_with_every_take_held_the_best_one_is_published(fast_profile, site_dir, tmp_path, monkeypatch):
    """Anchit, 2026-11-21: "ensure all songs like Sky Belongs To Nobody etc are published"."""
    _gate_on(monkeypatch)
    monkeypatch.setenv("ANCHOR_SHIP_BEST_HELD", "1")
    # a near miss (within a quarter of the spread of Anchit's songs): a take clearly off his sound
    # is not published as "the best held" since #112 (pipeline.near_miss)
    monkeypatch.setattr(pipeline, "gate_take", lambda *_, **__: _verdict(dict(SUNO_LIKE, melody_share=0.78)))
    meta = pipeline.make(fast_profile, "2026-10-25", tmp_path / "d", engine_name="fixture", art_mode="procedural",
                         catalog_path=site_dir / "data" / "catalog.json", retries=1)
    tries = meta["qc"]["attempts"]
    assert len(tries) == 2 and not any(a["ok"] for a in tries), "both takes were held by the gate"
    assert tries[-1]["chosen"] and tries[-1]["shipped_held"], "the best held take went out, last in the log"
    assert any(w.startswith("published as the best held take") for w in tries[-1]["warn"])
    assert (tmp_path / "d" / "meta.json").exists() and (tmp_path / "d" / "master.wav").exists()


@pytest.mark.slow
def test_the_best_passing_take_ships(fast_profile, site_dir, tmp_path, monkeypatch):
    """Six takes allowed, best of three: the run stops after the third pass and keeps the take
    that sits furthest inside Anchit's songs, not the first one that scraped through."""
    _gate_on(monkeypatch)
    monkeypatch.setenv("ANCHOR_TAKES", "6")
    monkeypatch.setenv("ANCHOR_BEST_OF", "3")
    verdicts = iter([_fail(),                                                      # take 1 fails
                     _verdict(dict(SUNO_LIKE, melody_share=0.80)),                 # take 2 scrapes through
                     _verdict(dict(SUNO_LIKE, melody_share=0.91, section_changes=15)),   # take 3 is the best
                     _verdict(SUNO_LIKE)])                                         # take 4 passes; that is three
    monkeypatch.setattr(pipeline, "gate_take", lambda *a, **k: next(verdicts))
    meta = pipeline.make(fast_profile, "2026-10-25", tmp_path / "d", engine_name="fixture", art_mode="procedural",
                         catalog_path=site_dir / "data" / "catalog.json")
    tries = meta["qc"]["attempts"]
    assert sorted(a["attempt"] for a in tries) == [0, 1, 2, 3], "stopped after the third pass"
    assert tries[-1]["attempt"] == 2 and tries[-1]["chosen"], "the shipped take is the best, and last in the log"
    assert sum(a["chosen"] for a in tries) == 1
    assert meta["brief"]["seed"] == tries[-1]["seed"]
    assert (tmp_path / "d" / "master.wav").exists()


def test_no_new_take_starts_that_would_run_past_the_jobs_limit(fast_profile, site_dir, tmp_path, monkeypatch):
    _gate_on(monkeypatch)
    monkeypatch.setattr(pipeline, "gate_take", _fail)
    with pytest.raises(pipeline.SongGateHeld) as held:
        pipeline.make(fast_profile, "2026-10-25", tmp_path / "d", engine_name="fixture", art_mode="procedural",
                      catalog_path=site_dir / "data" / "catalog.json", retries=4, deadline=time.time() + 60)
    assert len(held.value.attempts) == 1
    assert pipeline.time_for_another_take(None, [9999.0]) is True
    assert pipeline.time_for_another_take(time.time() + 3 * 3600, [3600.0]) is True
    assert pipeline.time_for_another_take(time.time() + 3600, [3600.0]) is False


def test_a_held_slot_gets_new_seeds_in_the_next_run(fast_profile, site_dir, tmp_path, monkeypatch):
    """The engine is seeded by the drop id: without a salt the next run would render the same
    failing takes again. Each run salts the seeds with its own id."""
    _gate_on(monkeypatch)
    monkeypatch.setattr(pipeline, "gate_take", _fail)
    seeds = {}
    for salt in ("", "4001", "4002"):
        monkeypatch.setenv("ANCHOR_SEED_SALT", salt)
        with pytest.raises(pipeline.SongGateHeld) as held:
            pipeline.make(fast_profile, "2026-10-25", tmp_path / f"d{salt}", engine_name="fixture",
                          art_mode="procedural", catalog_path=site_dir / "data" / "catalog.json", retries=0)
        seeds[salt] = held.value.attempts[0]["seed"]
    assert len(set(seeds.values())) == 3


@pytest.mark.slow
def test_a_queued_suno_song_gets_the_gate_as_a_note(fast_profile, site_dir, tmp_path, monkeypatch):
    """PR #147: queued tracks are gated too; a queued track that fails the song gate is held
    (never shipped unpublishable) rather than pushed out with only a warning."""
    _gate_on(monkeypatch)
    q = tmp_path / "queue"
    q.mkdir()
    _wav(q / "05_neon-bounce.wav", synth_techno(125.0, 165, 5))
    (q / "queue.json").write_text(json.dumps({
        "05_neon-bounce.wav": {"title": "Neon Bounce", "tags": "hard techno, 165 bpm",
                               "lyrics": "[Verse]\nNeon bounce on the floor\n[Chorus]\nNeon bounce\n"}
    }))
    asked = []
    monkeypatch.setattr(pipeline, "gate_take", lambda m, engine=None, **k: asked.append(engine) or _fail())
    monkeypatch.setattr(pipeline, "autofill", lambda *a, **k: None)
    monkeypatch.setattr("anchor.lyriccheck.enabled", lambda: True)
    monkeypatch.setattr("anchor.lyriccheck.check", lambda *a, **k: {"checked": True, "heard": "neon bounce on the floor", "notes": [], "coverage": 0.9})
    from anchor.music import FixtureEngine
    monkeypatch.setattr(pipeline, "get_engine", lambda *a, **k: FixtureEngine())
    with pytest.raises(pipeline.SongGateHeld) as held:
        pipeline.make(fast_profile, "2026-10-25", tmp_path / "d", art_mode="procedural",
                      catalog_path=site_dir / "data" / "catalog.json", queue_dir=q, retries=0)
    assert asked == ["queue", "fixture"]
    takes = sorted((tmp_path / "d" / "held-takes").glob("*.mp3"))
    assert takes and all(t.stat().st_size > 10_000 for t in takes), "a held song can be listened to"
    assert any("song gate:" in f for f in held.value.attempts[0]["fail"])


def test_a_take_that_cannot_be_copied_does_not_hide_the_hold(tmp_path):
    pipeline.keep_takes(tmp_path, [{"attempt": 0, "raw": tmp_path / "missing.wav", "mastered": None}])
    assert not list((tmp_path / "held-takes").glob("*.mp3"))


def test_make_on_the_command_line_exits_3_and_writes_why(tmp_path, monkeypatch):
    from anchor import __main__ as cli

    def held(*a, **k):
        raise pipeline.SongGateHeld("no take passed the song gate in 2 takes",
                                    [{"attempt": 0, "song_gate": {"verdict": "FAIL", "fails": ["ends in dead air (silent_tail_s 4.2 s, limit 3.0)"]}}])
    monkeypatch.setattr(pipeline, "make", held)
    out = tmp_path / "build" / "2026-10-25-2"
    assert cli.main(["make", "--date", "2026-10-25-2", "--out", str(out)]) == 3
    note = json.loads((out / "held.json").read_text())
    assert note["id"] == "2026-10-25-2" and note["reason"].startswith("no take passed")
    assert note["why"] == ["ends in dead air (silent_tail_s 4.2 s, limit 3.0)"]


def test_the_mac_and_the_cpu_render_the_xl_model_with_their_own_planners(fast_profile, monkeypatch):
    music = fast_profile.music
    mac, cpu, plain = renderer_settings(music, "mac"), renderer_settings(music, "cpu"), renderer_settings(music, "")
    # 2026-11-29: the Mac renders the full XL SFT with guidance, the model that follows the genre prompt
    assert mac["dit_model"] == "acestep-v15-xl-sft-Q8_0" and mac["lm_model"] == "acestep-5Hz-lm-4B-Q8_0"
    assert mac["steps"] == 50 and mac["guidance"] == 5.2 and mac["takes"] == 6 and mac["best_of"] == 1
    # 2026-12-01: CPU uses 2B SFT at 32 steps with real CFG (guidance 5.0), never turbo guidance 1.0
    assert cpu["dit_model"] == "acestep-v15-sft-Q8_0" and cpu["steps"] == 32 and cpu["guidance"] == 5.0
    assert cpu["lm_model"] == "acestep-5Hz-lm-0.6B-Q8_0" and cpu["takes"] == 3 and cpu["best_of"] == 1
    assert plain["dit_model"] == "acestep-v15-sft-Q8_0"            # no renderer named: the base settings
    with pytest.raises(ValueError):
        renderer_settings(music, "gpu-cluster")
    monkeypatch.setenv("ANCHOR_RENDERER", "mac")
    assert pipeline.take_plan(fast_profile, retries=1) == (6, 1)
    from anchor.music import one_engine
    eng = one_engine(music, "acestep_cpp")
    assert eng.dit_model == "acestep-v15-xl-sft-Q8_0.gguf" and eng.steps == 50 and eng.guidance == 5.2 and eng.shift == 3.0


def test_the_workflow_picks_the_mac_only_when_it_is_awake():
    text = (Path(__file__).resolve().parent.parent / ".github" / "workflows" / "daily.yml").read_text()
    assert "runs-on: ${{ fromJSON(needs.plan.outputs.runs_on) }}" in text
    assert "options: [auto, huggingface, kaggle, worker, mac, cpu]" in text and "ANCHOR_CLOUD_GPU_URL" in text
    assert "Trigger next song in continuous queue" in text and "needs.plan.outputs.renderer != 'wait'" in text
    assert "mac-watch:" in text and "gh run cancel" in text
    assert 'if [ "${WANT:-mac}" = "auto" ]; then' in text.split("\n  mac-watch:\n", 1)[1].split("\n  make:\n", 1)[0]
    assert 'if [ "$RC" = 3 ]' in text and text.count("steps.make.outputs.held != 'true'") >= 3
    assert "ANCHOR_SEED_SALT: ${{ github.run_id }}" in text and "requirements-gate.txt" in text
    assert "acestep-v15-xl-sft-Q8_0.gguf:5305828704" in text, "the Mac's 4B XL SFT DiT, with its byte size"
    assert "acestep-v15-xl-base-Q8_0.gguf:5305828704" in text, "the Mac's 4B XL base DiT for producer vocals"
    assert "acestep-v15-sft-Q8_0.gguf:2549527936" in text, "the CPU's 2B SFT DiT (real CFG), with its byte size"
    make = text.split("\n  make:\n", 1)[1].split("\n  pages:\n", 1)[0]
    # the Mac brings its own Python; the CPU engine build and the CPU models are CPU-only, so a
    # kaggle render never builds them (2026-12-18)
    assert "if: env.ANCHOR_RENDERER != 'mac'\n        with:\n          python-version" in make, "setup-python off the Mac"
    assert "env.ANCHOR_RENDERER == 'cpu'" in make
    assert "/opt/homebrew/bin/python3.12" in make and 'echo "$VENV/bin" >> "$GITHUB_PATH"' in make


def test_the_mac_setup_script_only_lets_the_daily_workflow_on_main_use_the_mac():
    import subprocess
    root = Path(__file__).resolve().parent.parent
    script = (root / "scripts" / "mac-runner-setup.sh").read_text()
    assert subprocess.run(["bash", "-n", str(root / "scripts" / "mac-runner-setup.sh")]).returncode == 0
    assert "restricted_to_workflows=true" in script and ".github/workflows/daily.yml@refs/heads/main" in script
    assert "ANCHOR_MAC_SEEN" in script and "--remove" in script and "--labels \"anchor-mac\"" in script


@pytest.mark.slow
def test_the_gate_measures_a_static_loop_as_not_a_song(tmp_path):
    """The real measure (librosa): a 40 s synthetic loop with no sections is not a song."""
    f = _wav(tmp_path / "loop.wav", synth_techno(40.0, 165, 7))
    r = songgate.check(f)
    assert r["verdict"] == "FAIL" and set(r["measures"]) >= set(songgate.CHECKS)
    assert any(x["check"] in ("section_changes", "melody_share", "most_different_parts") for x in r["fails"])


def test_the_master_resamples_without_soxr_on_an_ffmpeg_that_lacks_it(monkeypatch):
    """Homebrew's ffmpeg on the Mac renderer has no soxr; the master asked for it and failed."""
    import subprocess as sp
    from anchor import audio
    monkeypatch.setattr(audio, "_RESAMPLER", None)
    monkeypatch.setattr(audio.subprocess, "run", lambda *a, **k: sp.CompletedProcess(a, 1, b"", b"unavailable"))
    assert audio.resampler().startswith("resampler=swr")
    monkeypatch.setattr(audio, "_RESAMPLER", None)
    monkeypatch.setattr(audio.subprocess, "run", lambda *a, **k: sp.CompletedProcess(a, 0, b"", b""))
    assert audio.resampler() == "resampler=soxr"


def test_a_title_the_singer_cannot_say_is_replaced_on_the_next_take(fast_profile, site_dir, tmp_path, monkeypatch):
    """2026-10-31 dry run on the Mac: "Bolts And Boogie" was heard as boats, balls, bold on all
    four takes; the run then failed instead of holding the slot. A title sung wrong is never
    published, not even as the best held take."""
    from anchor import lyriccheck
    monkeypatch.setenv("ANCHOR_SONG_GATE", "1")
    monkeypatch.setenv("ANCHOR_SHIP_BEST_HELD", "1")
    monkeypatch.setattr(lyriccheck, "enabled", lambda: True)
    titles = []

    def check(raw, sheet, title):
        titles.append(title)
        # the real lyriccheck.check() always returns coverage (None only when the sheet is too
        # short to measure), so the stub reports it too: without it the pipeline appended a
        # "0 percent of the written words" failure after the title failure, and the hold was read
        # as a lyric failure rather than the title this test is about
        return {"heard": "x", "notes": [], "misheard": [title.split()[0].lower()], "checked": True,
                "coverage": 1.0}
    monkeypatch.setattr(lyriccheck, "check", check)

    class Engine(FixtureEngine):
        name = "acestep_cpp"

        def generate(self, brief, out_dir):
            wav, stats = super().generate(brief, out_dir)
            return wav, {**stats, "engine": "acestep_cpp"}
    monkeypatch.setattr(pipeline, "get_engine", lambda *a, **k: Engine())
    with pytest.raises(pipeline.SongGateHeld) as held:
        pipeline.make(fast_profile, "2026-10-31", tmp_path / "d", art_mode="procedural",
                      catalog_path=site_dir / "data" / "catalog.json", use_queue=False, retries=2)
    assert len(titles) == 3 and len(set(titles)) == 3, titles
    assert all("title sung wrong" in a["fail"][-1] for a in held.value.attempts), "held, not a red run"


def test_mac_takes_lean_on_anchits_own_songs_for_their_tone(tmp_path, monkeypatch):
    """ace-synth --ref-audio with one of Anchit's nine Suno songs (2026-10-31: "songs need to be
    improved much more"). Picked by seed, so the takes of a song lean on different references."""
    from anchor.music import AceStepCpp
    refs = tmp_path / "refs"
    refs.mkdir()
    for n in ("a.mp3", "b.mp3", "c.wav", "notes.txt"):
        (refs / n).write_bytes(b"x")
    eng = AceStepCpp("bin", "models", "dit", None, ref_dir=refs)
    picked = {eng.reference({"seed": s}).name for s in range(30)}
    assert picked == {"a.mp3", "b.mp3", "c.wav"}
    assert AceStepCpp("bin", "models", "dit", None).reference({"seed": 1}) is None, "no references: plain text to music"
    assert AceStepCpp("bin", "models", "dit", None, ref_dir=tmp_path / "missing").reference({"seed": 1}) is None
    from anchor.config import load_profile
    songs = load_profile().music["reference_songs"]
    names = " ".join(songs)
    assert len(songs) == 4 and all(u.endswith(".mp3") for u in songs)
    for ref in ("outrun-your-shadow", "kindness-needs-truth", "move-before-thunder", "project-mayhem"):
        assert ref in names, ref     # Anchit's major references, 2026-11-20
    text = (Path(__file__).resolve().parent.parent / ".github" / "workflows" / "daily.yml").read_text()
    assert 'echo "ANCHOR_REF_DIR=$G/refs" >> "$GITHUB_ENV"' in text


@pytest.mark.slow
def test_a_song_that_cuts_to_silence_in_the_middle_fails():
    """Anchit, 2026-11-01: songs are breaking in between. Who Started The Dance cut to digital
    silence for 0.3 s at 2:08; none of his nine Suno songs ever does."""
    sr = 22050
    t = np.arange(sr * 60) / sr
    y = 0.3 * np.sin(2 * np.pi * 110 * t) * (0.6 + 0.4 * (np.sin(2 * np.pi * 2.5 * t) > 0))
    assert songgate.holes_and_breaks(y, sr) == (0, 0)
    broken = y.copy()
    for at in (20.0, 31.0, 44.5):
        broken[int(at * sr):int((at + 0.3) * sr)] = 0.0
    holes, breaks = songgate.holes_and_breaks(broken, sr)
    assert holes == 3 and breaks == 3
    fails = songgate.judge({**SUNO_LIKE, "silence_holes": holes})
    assert [f["check"] for f in fails] == ["silence_holes"]
    assert songgate.judge({**SUNO_LIKE, "breaks": 6})[0]["why"] == "the music keeps breaking off in the middle"


def test_a_take_measured_before_the_new_checks_is_still_judged():
    old = {k: v for k, v in SUNO_LIKE.items() if k not in ("silence_holes", "breaks")}
    assert songgate.judge(old) == []


def test_hard_tech_needs_a_heavy_distorted_low_end():
    """Anchit, 2026-11-10: the hard tech was missing. Measured on the releases: his songs 0.64 to
    0.81 of their energy in the kick and sub with crest 2.20 to 2.67; Bleed Beside Me 0.23 and
    4.42, Sweat The Ghost Out crest 3.41, Doors Blown Open 0.54, Sunrise at the Fence 0.58."""
    soft = {**SUNO_LIKE, "low_end_share": 0.232, "low_end_crest": 4.42}
    assert [f["check"] for f in songgate.judge(soft)] == ["low_end_share", "low_end_crest"]
    assert songgate.reasons({"fails": songgate.judge(soft)})[0].startswith("not hard tech: the kick and bass are too light")
    assert songgate.judge({**SUNO_LIKE, "low_end_crest": 3.41})[0]["check"] == "low_end_crest"


@pytest.mark.slow
def test_the_low_end_measure_tells_a_distorted_kick_from_a_light_one():
    pytest.importorskip("librosa")
    sr = 22050
    t = np.arange(int(sr * 70)) / sr
    beat = 60 / 170
    ph = (t % beat)
    kick = np.sin(2 * np.pi * (50 + 120 * np.exp(-ph * 40)) * ph) * np.exp(-ph * 9)
    hats = np.random.default_rng(1).normal(0, 1, len(t)) * np.exp(-((t + beat / 2) % beat) * 60)
    hard = np.tanh(4 * (kick + 0.6 * np.sin(2 * np.pi * 45 * t))) * 0.8 + 0.05 * hats
    light = 0.25 * kick + 0.5 * hats + 0.3 * np.sin(2 * np.pi * 880 * t) * (np.sin(2 * np.pi * 0.5 * t) > 0)
    hs, hc = songgate.low_end(hard.astype(np.float32), sr)
    ls, lc = songgate.low_end(light.astype(np.float32), sr)
    assert hs >= 0.62 and hc <= 2.72, (hs, hc)
    assert ls < 0.62, (ls, lc)


def test_the_hard_tech_kick_and_bass_checks_judge_hard_tech_songs_only():
    # 2026-11-12: acid, psy and rap takes were failed as "not hard tech"
    light = {**SUNO_LIKE, "low_end_share": 0.5, "low_end_crest": 3.4}
    assert {f["check"] for f in songgate.judge(light)} == {"low_end_share", "low_end_crest"}
    assert songgate.judge(light, hard=False) == []


# the nine songs of our own desk that Anchit called "too distorted" or that were made the same way, and
# the twelve he made and chose himself: (squared_peaks_pct, punch_db) as measured on 2026-12-25
DISTORTED = ((0.554, 7.72), (0.41, 7.98), (1.033, 7.33), (1.122, 7.03), (0.438, 7.63), (0.438, 7.54), (0.508, 7.47), (0.64, 7.16), (0.681, 7.64))
HIS_OWN = ((0.117, 8.47), (0.129, 8.99), (0.079, 8.5), (0.14, 9.54), (0.115, 9.71), (0.085, 9.48), (0.09, 8.25), (0.249, 8.13), (0.228, 8.52),
           (0.065, 9.7), (0.234, 9.64), (0.107, 8.48))


@pytest.mark.parametrize("hard", (True, False))
def test_songs_as_distorted_as_the_ones_he_disliked_are_refused_in_every_genre(hard):
    for squared, punch in DISTORTED:
        fails = {f["check"] for f in songgate.judge({**SUNO_LIKE, "squared_peaks_pct": squared, "punch_db": punch}, hard)}
        assert fails == {"squared_peaks_pct", "punch_db"}
    for squared, punch in HIS_OWN:
        assert songgate.judge({**SUNO_LIKE, "squared_peaks_pct": squared, "punch_db": punch}, hard) == []


def test_a_clipper_is_heard_and_turning_the_volume_down_does_not_hide_it():
    sr = 22050
    t = np.arange(sr * 70) / sr
    ph = t % 0.4
    open_ = np.sin(2 * np.pi * 55 * ph) * np.exp(-ph * 9) + 0.12 * np.random.default_rng(1).normal(0, 1, len(t))
    clipped = np.tanh(open_ * 5) * 0.3
    (a, b), (c, d) = songgate.openness(open_, sr), songgate.openness(clipped, sr)
    assert a <= 0.33 and b >= 8.05, (a, b)
    assert c > 0.33 and d < 8.05, (c, d)


def test_a_number_that_is_not_a_number_never_passes():
    fails = [f["check"] for f in songgate.judge({"squared_peaks_pct": float("nan"), "punch_db": float("nan")})]
    assert fails == ["squared_peaks_pct", "punch_db"]
    assert len(songgate.openness(np.random.default_rng(0).normal(size=4000), 22050)) == 2
