"""What Anchit asked for on 2026-12-22, as checks: beats of its own, drops that arrive, a structure
that holds, a story, a bounce, and independent parts that can send each other's work back."""
import itertools
import json
import random
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("numba")
from anchor import songbook                                                       # noqa: E402
from anchor.producer import critic, india, mix, room, score, story, voice                # noqa: E402

BOOK = songbook.load()


def write(song_id="starve-the-envy", seed=33, **k):
    song = songbook.find(song_id)
    k = {"bpm": 150, "key": "D minor", "group": "hiphop", "shape": "twice"} | k
    return score.write(song.title, seed=seed, words=story.words_for(song), **k)


@pytest.fixture(scope="module")
def short():
    """One short song, played once with its parts kept apart."""
    s = write(want_s=60)
    keep = {"verse": 8, "build": 8, "drop": 16, "break": 8, "build2": 4, "final": 8, "outro": 4}
    at, secs = 0, []
    for sec in s.sections:
        if sec.name in keep:
            sec.bars, sec.start = keep.pop(sec.name), at
            at += sec.bars
            secs.append(sec)
    s.sections = secs
    return s, mix.play(s, stems=True)


# ---------------------------------------------------------------- beats of its own
def test_forty_songs_have_forty_grooves_and_hooks():
    past = []
    for i in range(40):
        s = write(seed=i, group=("hardtech", "psy", "rap")[i % 3], past=past)
        past.append(s.fingerprint())
    for a, b in itertools.combinations(past, 2):
        assert a["bass"] != b["bass"] or a["perc"] != b["perc"]
        assert (a["hook_steps"], a["hook_degrees"]) != (b["hook_steps"], b["hook_degrees"])


def test_the_same_seed_is_the_same_song():
    assert write(seed=5).as_dict() == write(seed=5).as_dict()


@pytest.mark.parametrize("seed", range(12))
def test_the_bass_leaves_the_kick_alone_and_pulls_against_it(seed):
    g = write(seed=seed, group="hardtech").groove
    for line in (g["bass"], g["bass_b"]):
        assert not [x for x in line if x % 4 == 0]
    assert 1.0 <= score.pull(g["bass"]) <= 2.25
    assert max(abs(v) for v in g["offset_ms"].values()) <= 10


@pytest.mark.parametrize("seed", range(12))
def test_a_hook_is_singable_and_never_sticks_to_the_edge(seed):
    h = write(seed=seed).hook
    assert -3 <= min(h["degrees"]) and max(h["degrees"]) <= 9
    assert max(len(list(g)) for _, g in itertools.groupby(h["degrees"])) <= 4
    assert h["answer"] != h["degrees"]


# ---------------------------------------------------------------- structure and story
@pytest.mark.parametrize("shape", score.SHAPES)
def test_every_shape_is_whole_phrases_with_a_turn_between_the_drops(shape):
    s = write(shape=shape)
    names = [x.name for x in s.sections]
    assert all(x.bars % 4 == 0 for x in s.sections)
    assert [x.start for x in s.sections] == [sum(y.bars for y in s.sections[:i]) for i in range(len(s.sections))]
    assert names.index("drop") < names.index("break") < names.index("build2") < names.index("final")
    assert 165 <= s.duration_s <= 215


def test_every_song_in_the_book_keeps_its_scene_turn_and_hook():
    for song in BOOK:
        w = story.words_for(song)
        assert w["verse"] and w["break"] and w["build"] and w["drop"], song.id
        sung = " ".join(sum(w.values(), [])).lower()
        assert set(songbook._words(song.title)) & set(songbook._words(sung)), song.id


def test_only_a_slow_song_puts_a_drop_between_the_two_halves_of_its_verse():
    """Hold The Night Open, 2026-12-26: "You wrote your number on my hand", then 45 seconds of drop
    before "as if I would not understand". Anchit: "wrong cuts merged together"."""
    song = songbook.find("starve-the-envy")
    for shape in score.SHAPES:
        for again in range(4):
            s = write(shape=shape, bpm=150, redo={"sections": again})
            assert s.at("verse2") is None and s.at("verse").words == story.words_for(song)["verse"]
    s = write(shape="classic", bpm=94)
    assert s.at("verse").words + s.at("verse2").words == story.words_for(song)["verse"]


def test_a_short_hook_is_sung_whole():
    """"I didn't want you to know" without "and I've been hiding it all night" is half a thought."""
    w = story.words_for(songbook.find("i-came-alone"))
    assert w["build"][-1] == "and I've been hiding it all night" and len(w["build2"]) == 4


def test_one_player_keeps_the_tune_through_a_drop():
    """Until 2026-12-26 sitar and synth took turns every two to eight bars, eleven to fourteen sudden
    changes a minute against one to six in Anchit's own techno. Others may join; the first one stays."""
    s = write(group="hardtech", bpm=150, shape="classic")
    bus = mix.play(s, stems=True)["bus"]
    lead = bus["sitar"] if s.india else bus["lead"]
    d = s.at("drop")
    each = [level(lead, s, d.start + k, beats=8) for k in range(0, d.bars, 2)]
    assert min(each) > max(each) - 9, [round(x) for x in each]


# ---------------------------------------------------------------- the drop, on the sample
def level(x, s, bar, beats=4.0, lo=None, hi=None):
    a = int(bar * s.bar_s * mix.SR)
    y = x[a:a + int(beats * s.bar_s / 4 * mix.SR)]
    y = mix.S.band(y, lo, hi) if lo else y
    return 10 * np.log10(np.mean(y ** 2) + 1e-9)


def test_the_bass_goes_the_room_goes_quiet_and_the_drop_lands(short):
    s, r = short
    d, b = s.at("drop"), s.at("build")
    drop, tail = level(r["mix"], s, d.start), level(r["mix"], s, d.start - 1)
    assert drop - tail > 3
    assert level(r["mix"], s, d.start, lo=30, hi=120) - level(r["mix"], s, d.start - 2, 4, 30, 120) > 9
    assert level(r["mix"], s, d.start - 0.25, 0.5) < drop - 12
    assert level(r["mix"], s, s.at("verse").start + 4) < drop - 1.5 and b.bars == 8


def test_the_bass_ducks_under_the_kick_and_comes_back(short):
    s, r = short
    bass, d = r["bus"]["bass"], s.at("drop").start
    step = s.bar_s / 16
    hit = [np.abs(bass[int((k + 0.002) * mix.SR):int((k + 0.02) * mix.SR)]).mean() for k in r["kicks"] if d <= k / s.bar_s < d + 8]
    after = [np.abs(bass[int((k + 2 * step) * mix.SR):int((k + 3 * step) * mix.SR)]).mean() for k in r["kicks"] if d <= k / s.bar_s < d + 8]
    assert np.mean(after) > 1.5 * np.mean(hit)


def test_it_rings_out_and_never_clips(short):
    s, r = short
    x = r["mix"]
    assert np.isfinite(x).all() and np.abs(x).max() <= 1.0
    assert np.abs(x[-mix.SR // 10:]).max() < 0.01


def test_the_band_steps_back_under_her_words_and_a_kick_cannot_flatten_them(short):
    """Rehearsals of 2026-12-23: words that were clear on her own were lost in the mix."""
    s, _ = short
    n = int(s.duration_s * mix.SR)
    a, b = int(s.at("verse").start * s.bar_s * mix.SR), int(s.at("build").start * s.bar_s * mix.SR)
    t = np.arange(n) / mix.SR
    lead = np.zeros((n, 2), np.float32)
    syllables = 0.35 * np.clip(np.sin(2 * np.pi * 3 * t), 0, 1) * sum(np.sin(2 * np.pi * 220 * k * t) / k for k in range(1, 16))
    lead[a:b] = syllables[a:b, None]
    sung, bare = mix.play(s, voice=lead, stems=True), short[1]["mix"]
    x, own = sung["mix"], sung["bus"]["voice"]
    assert np.isfinite(x).all() and np.abs(x).max() <= 0.97                    # she goes on last, and it still cannot clip
    words = lambda y: 10 * np.log10(np.mean(mix.S.band(y[a:b], 800, 4500) ** 2))      # noqa: E731
    own = own * 0.86 * mix.VOICE_OVER
    over = words(own) - words(x - own)                                         # 2.1 dB before the band stopped playing fills behind her
    assert over > 3, f"her words stand {over:.1f} dB over the band"
    assert words(bare) - words(x - own) > 2.5, "and the band steps back for them"
    c = int((s.at("drop").start + 4) * s.bar_s * mix.SR)
    drop = lambda y: 10 * np.log10(np.mean(y[c:c + 8 * mix.SR] ** 2))                 # noqa: E731
    assert abs(drop(x) - drop(bare)) < 0.5, "a drop nobody sings in is left alone"


# ---------------------------------------------------------------- the critic and the room
HEARD = {"pulse_db": 6.0, "repeat": 0.9, "drops": 2, "drop_jump_db": 7.0, "low_return_db": 30.0, "quiet_share": 0.45, "alike": 0.5,
         "profile": [0.0, 1.0, 2.0]}


@pytest.mark.parametrize("change,part", [({"pulse_db": 0.4}, "groove"), ({"repeat": 0.98}, "groove"), ({"drops": 0}, "sections"),
                                         ({"drop_jump_db": 1.0}, "sections"), ({"alike": 0.99}, "groove")])
def test_the_critic_names_the_part_that_is_weak(change, part):
    assert critic.judge(HEARD) == []
    assert [n["part"] for n in critic.judge(HEARD | change)] == [part]


def test_the_critic_hears_a_loop_that_never_drops():
    n = int(48000 * 60)
    t = np.arange(n) / 48000
    loop = np.sin(2 * np.pi * 50 * t) * np.exp(-((t * 2.5) % 1) * 6)
    assert {"drops"} <= {x["check"] for x in critic.judge(critic.listen(loop, 150))}


def test_a_refused_groove_is_redrawn_and_the_hook_is_kept():
    seen, answers = [], iter([HEARD | {"repeat": 0.99}, dict(HEARD)])
    s, _, rounds = room.band(songbook.find("starve-the-envy"), bpm=150, key="D minor", seed=3, group="rap",
                             play=lambda sheet: seen.append(sheet) or {"mix": None}, listen=lambda *_, **k: dict(next(answers)))
    assert len(rounds) == 2 and rounds[1]["redone"] == {"groove": 1}
    assert seen[0].groove != seen[1].groove and seen[0].hook == seen[1].hook and s is seen[1]


def test_a_band_the_critic_never_accepts_is_never_sung_over():
    with pytest.raises(room.NotGoodEnough):
        room.band(songbook.find("starve-the-envy"), bpm=150, key="D minor", seed=3, group="rap",
                  play=lambda sheet: {"mix": None}, listen=lambda *_, **k: HEARD | {"drops": 0})


def test_our_own_song_is_judged_on_its_exact_grid(short):
    """A search for the tempo went to the wrong grid in 3 of 12 songs and sent good bands back."""
    s, r = short
    h = critic.listen(r["mix"], s.bpm, ours=True)
    assert h["bpm"] == s.bpm and abs(h["bars"] - s.bars) <= 1
    assert any(abs(b - s.at("drop").start) <= 1 for b in h["drop_bars"]) and h["pulse_db"] > 1


def test_a_song_sent_back_for_its_shape_comes_back_with_another():
    a, b = write(), write(redo={"sections": 1})
    assert [(x.name, x.bars) for x in a.sections] != [(x.name, x.bars) for x in b.sections] and a.shape != b.shape
    assert b.sound["back_db"] > 0 == a.sound["back_db"] and a.hook == b.hook and a.groove == b.groove


def test_later_songs_really_get_to_see_the_earlier_ones():
    """The catalogue dropped the field, so every song was written as if it were the first."""
    from anchor import catalog
    drop = {"id": "2026-12-23", "date": "2026-12-23", "title": "x", "room": write().fingerprint() | {"profile": [0.0, 1.0]}}
    seen = room.past_songs(catalog.history(catalog.upsert({"drops": []}, drop)))
    assert seen == [drop["room"]]
    fresh, aware = write(), write(past=seen)
    assert score.distance(aware.groove["bass"], seen[0]["bass"]) >= 0.34 > score.distance(fresh.groove["bass"], seen[0]["bass"])
    assert aware.sound["lead"] != seen[0]["lead"]


@pytest.mark.parametrize("shape", score.SHAPES)
@pytest.mark.parametrize("bpm", [88, 94, 108, 128, 174, 190])
def test_a_slow_song_is_no_longer_than_a_fast_one(shape, bpm):
    s = write(shape=shape, bpm=bpm)
    assert 160 <= s.duration_s <= 215 and all(x.bars % 4 == 0 and x.bars >= 4 for x in s.sections)
    assert s.at("build").bars >= 8 and s.at("build2").bars >= 8


def test_every_answer_differs_and_both_bass_lines_pull():
    for seed in range(300):
        s = write(seed=seed)
        assert s.hook["answer"] != s.hook["degrees"]
        assert 1.0 <= score.pull(s.groove["bass_b"]) <= 2.25


# ---------------------------------------------------------------- the singer
def test_a_take_is_cut_at_its_bars_and_lands_under_the_right_words():
    s = write()
    parts = voice.sheet(s)
    n = lambda b: int(round(b * s.bar_s * voice.SR))                             # noqa: E731
    take = np.zeros((n(sum(p["bars"] for p in parts)), 2), np.float32)
    for i, p in enumerate(parts):
        take[n(p["at"]) + 4000:n(p["at"]) + 8000] = (i + 1) / 20
    out = voice.place(s, take)
    for i, p in enumerate(parts):
        assert out[n(p["bar"]) + 6000, 0] == pytest.approx((i + 1) / 20, rel=0.15)


def test_she_is_laid_in_whole_and_nothing_of_her_is_repeated():
    """Sections that follow each other are one stretch, uncut; drops and outro hold no pasted phrase
    (in every rehearsal nobody sang there, and a sampled hook was heard as a wrong cut)."""
    s = write()
    parts = voice.sheet(s)
    n = lambda b: int(round(b * s.bar_s * voice.SR))                             # noqa: E731
    assert {p["name"] for p in parts} <= {"intro", "verse", "verse2", "build", "break", "build2"}
    take = np.full((n(sum(p["bars"] for p in parts)), 2), 0.3, np.float32)
    out = voice.place(s, take)
    assert len(voice.runs(s)) < len(parts) and sum(b for _, _, b in voice.runs(s)) == sum(p["bars"] for p in parts)
    for _, bar, bars in voice.runs(s):
        assert np.allclose(out[n(bar) + 2000:n(bar + bars) - 2000], 0.3), "a cut inside a stretch she sang in one go"
    for name in ("drop", "drop2", "final", "outro"):
        if s.at(name):
            assert not out[n(s.at(name).start) + 10:n(s.at(name).start + s.at(name).bars) - 10].any()


def test_a_take_whose_voice_cannot_be_separated_costs_a_take_and_not_the_run(tmp_path, monkeypatch, short):
    s, played = short

    class Singer:
        def generate(self, brief, out_dir):
            return Path(brief["src_audio"]), {}
    monkeypatch.setattr(room, "band", lambda *a, **k: (s, played, [{"heard": HEARD}]))
    monkeypatch.setattr("anchor.lyrics.vocal_stem", lambda *a: None)
    brief = {"id": "2026-12-22", "theme": "starve-the-envy", "bpm": 150, "key": "D minor", "duration_s": 180, "title": "Starve The Envy"}
    with pytest.raises(room.NotGoodEnough, match="could not be separated"):
        room.RoomEngine(Singer()).generate(brief, tmp_path)


def test_a_missing_turn_is_noticed():
    s = write()
    take = np.random.default_rng(0).normal(0, 0.1, (int(voice.request(s)["duration_s"] * voice.SR), 2)).astype(np.float32)
    assert voice.silent_lines(s, take) == []
    p = next(x for x in voice.sheet(s) if x["name"] == "break")
    a, b = (int(x * s.bar_s * voice.SR) for x in (p["at"], p["at"] + p["bars"]))
    take[a:b] = 0
    assert voice.silent_lines(s, take) == ["nobody sings in the break"]


def test_only_the_part_she_missed_is_sung_again_and_the_rest_is_kept(tmp_path, monkeypatch, short):
    """The daily run of 2026-12-23: 61 percent of the words, and a breakdown nobody sang. It lost the song."""
    s, played = short
    asked = []

    class Singer:
        def generate(self, brief, out_dir):
            out_dir.mkdir(parents=True)
            t = np.arange(int(brief["duration_s"] * 48000)) / 48000
            first = not asked
            x = 0.3 * np.sin(2 * np.pi * (330 if first else 440) * t) * (np.sin(2 * np.pi * 1.5 * t) > 0)
            if first:
                p = next(p for p in voice.sheet(s) if p["name"] == "break")
                x[int(p["at"] * s.bar_s * 48000):int((p["at"] + p["bars"]) * s.bar_s * 48000)] = 0
            asked.append(brief)
            room.write_wav(out_dir / "take.wav", np.stack([x, x], 1))
            return out_dir / "take.wav", {"total_s": 10}
    monkeypatch.setattr(room.RoomEngine, "can_hear", staticmethod(lambda: False))
    lead, _, stats, clear = room.RoomEngine(Singer()).sing(s, played["backing"], {"seed": 5}, tmp_path)
    assert len(asked) == 2 and "[Bridge - soft]" in asked[1]["lyrics"] and "[Verse]" not in asked[1]["lyrics"]
    assert asked[1]["duration_s"] < asked[0]["duration_s"] / 2 and asked[0]["seed"] != asked[1]["seed"]
    assert asked[0]["caption"] == asked[1]["caption"] and stats["total_s"] == 20
    assert voice.silent_lines(s, lead) == [] and set(clear.values()) == {1.0}
    pitch = lambda p: np.argmax(np.abs(np.fft.rfft(lead[int(p["at"] * s.bar_s * 48000):][:48000, 0])))  # noqa: E731
    assert {p["name"]: round(int(pitch(p)), -1) for p in voice.sheet(s)} == {p["name"]: 440 if p["name"] == "break" else 330 for p in voice.sheet(s)}


def test_several_passes_from_one_gpu_call_give_the_clearest_of_each_part(tmp_path, monkeypatch, short):
    """The free GPU gives a few calls a day (2026-12-23), so one call sings several passes."""
    s, played = short
    asked, hz = [], (300, 400, 500)

    class Singer:
        def generate(self, brief, out_dir):
            asked.append(brief)
            out_dir.mkdir(parents=True)
            t = np.arange(int(brief["duration_s"] * 48000)) / 48000
            x = np.concatenate([0.3 * np.sin(2 * np.pi * f * t) for f in hz])           # joined end to end, as the worker does
            room.write_wav(out_dir / "take.wav", np.stack([x, x], 1))
            return out_dir / "take.wav", {"total_s": 40, "batch": 3}
    names = [p["name"] for p in voice.sheet(s)]
    # pass 2 is clearest overall and keeps every part it sings well; only its lost breakdown comes from another
    says = {300: dict.fromkeys(names, 0.4) | {"break": 0.7}, 400: dict.fromkeys(names, 0.8) | {"break": 0.1},
            500: dict.fromkeys(names, 0.5) | {"build": 0.9, "break": 0.6}}

    def made_out(_s, x, _heard):
        return dict(says[round(int(np.argmax(np.abs(np.fft.rfft(x[:48000, 0])))), -2)])
    monkeypatch.setattr(voice, "made_out", made_out)
    monkeypatch.setattr(room.RoomEngine, "can_hear", staticmethod(lambda: False))
    lead, _, stats, clear = room.RoomEngine(Singer(), sing_batch=3, passes=1).sing(s, played["backing"], {"seed": 5}, tmp_path)
    assert len(asked) == 1 and asked[0]["engine_request"]["synth_batch_size"] == 3
    assert clear == dict.fromkeys(names, 0.8) | {"break": 0.7} and len(lead) == len(voice.backing_for(s, played["backing"]))
    at = {p["name"]: int(p["at"] * s.bar_s * 48000) for p in voice.sheet(s)}
    pitch = {k: round(int(np.argmax(np.abs(np.fft.rfft(lead[a + 4000:a + 52000, 0])))), -1) for k, a in at.items()}
    assert pitch == dict.fromkeys(names, 400) | {"break": 300}


def test_an_engine_that_sings_once_is_asked_once_and_read_as_one(tmp_path, monkeypatch, short):
    s, played = short

    class Singer:
        def generate(self, brief, out_dir):
            assert "synth_batch_size" not in brief["engine_request"]
            return Path(brief["src_audio"]), {"total_s": 1}
    monkeypatch.setattr(voice, "alone", lambda x, *_: (x, 0.0))
    monkeypatch.setattr(voice, "made_out", lambda *a: {"verse": 1.0})
    monkeypatch.setattr(room.RoomEngine, "can_hear", staticmethod(lambda: False))
    lead, *_ = room.RoomEngine(Singer()).sing(s, played["backing"], {"seed": 5}, tmp_path)
    assert abs(np.abs(lead).max() - np.abs(voice.backing_for(s, played["backing"])).max()) < 0.1


def test_a_section_is_judged_on_its_own_words_and_a_wrong_title_costs_it():
    s = write()
    n = lambda b: int(round(b * s.bar_s * voice.SR))                                # noqa: E731
    x = np.random.default_rng(0).normal(0, 0.1, (n(sum(p["bars"] for p in voice.sheet(s))), 2)).astype(np.float32)
    parts = {x[n(p["at"]):n(p["at"]) + n(p["bars"])].tobytes(): p for p in voice.sheet(s)}
    words = lambda clip: " ".join(parts[clip.tobytes()]["words"])                   # noqa: E731  each section is played alone
    assert set(voice.made_out(s, x, words).values()) == {1.0}
    wrong = voice.made_out(s, x, lambda c: words(c).replace("Starve", "Star").replace("starve", "star"))
    assert wrong["build"] < 0.5 and wrong["verse"] == 1.0
    lost = voice.made_out(s, x, lambda c: "" if parts[c.tobytes()]["name"] == "break" else words(c))
    assert lost["break"] == 0 and lost["verse"] == 1.0


def test_a_band_too_light_for_the_song_gate_is_rebalanced_before_anyone_sings():
    """Tell The Mountain No, 2026-12-23: its band weighed 0.45 of 0.62 before an hour of singing."""
    light = {"low_end_share": 0.45, "melody_share": 0.80}
    down = room.balance({}, light, hard=True)
    assert 4 < down <= 7 and room.balance({"over_db": 7.0}, light, hard=True) is None, "and never past seven"
    assert room.balance({}, light, hard=False) is not None and room.balance({}, light | {"melody_share": 0.85}, hard=False) is None
    assert room.balance({}, {"low_end_share": 0.70, "melody_share": 0.86}, hard=True) is None
    weighed, sheets = [light, {"low_end_share": 0.69, "melody_share": 0.82}], []
    s, _, _ = room.band(songbook.find("tell-the-mountain-no"), bpm=152, key="D minor", seed=3, group="hardtech",
                        play=lambda s: sheets.append(dict(s.sound)) or {"mix": None}, listen=lambda *a, **k: dict(HEARD),
                        scales=lambda x: weighed.pop(0))
    assert len(sheets) == 2 and "over_db" not in sheets[0] and s.sound["over_db"] == sheets[1]["over_db"] == down


def test_every_take_gets_a_band_of_its_own(tmp_path, monkeypatch, short):
    """A band the song gate refuses must not be sung over again for the next hour."""
    s, played = short
    seeds = []
    monkeypatch.setattr(room, "band", lambda *a, **k: seeds.append(k["seed"]) or (s, played, [{"heard": HEARD}]))
    monkeypatch.setattr(room.voice, "alone", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))

    class Singer:
        def generate(self, brief, out_dir):
            return Path(brief["src_audio"]), {}
    eng = room.RoomEngine(Singer())
    for n in range(3):
        brief = {"id": "2026-12-22", "theme": "starve-the-envy", "bpm": 150, "key": "D minor", "duration_s": 180, "attempt": n}
        with pytest.raises(room.NotGoodEnough):
            eng.generate(brief, tmp_path / str(n))
    assert len(set(seeds)) == 3


def test_the_room_only_sits_round_an_engine_that_can_sing_over_a_band():
    class Plain:
        pass

    class Singer:
        sings_over = True
    on = {"producer": {"enabled": True, "sing_model": "m", "sampler": {"shift": 1.0}}}
    assert isinstance(room.seat(Singer(), on, []), room.RoomEngine)
    assert isinstance(room.seat(Plain(), on, []), Plain)
    assert isinstance(room.seat(Singer(), {}, []), Singer)


def test_a_take_end_to_end_with_a_stand_in_singer(tmp_path, monkeypatch, short):
    """The whole hand-over on real files: backing out, voice back, one song, its sheet and notes."""
    s, played = short
    asked = {}

    class Singer:
        sings_over = True

        def generate(self, brief, out_dir):
            asked.update(brief)
            out_dir.mkdir(parents=True)
            t = np.arange(int(brief["duration_s"] * 48000)) / 48000
            tone = 0.3 * np.sin(2 * np.pi * 330 * t) * (np.sin(2 * np.pi * 1.5 * t) > 0)
            room.write_wav(out_dir / "take.wav", np.stack([tone, tone], 1))
            return out_dir / "take.wav", {"engine": "stand-in"}
    monkeypatch.setattr(room, "band", lambda *a, **k: (s, played, [{"heard": HEARD}]))
    brief = {"id": "2026-12-22", "theme": "starve-the-envy", "bpm": 150, "key": "D minor", "duration_s": 180, "title": "Starve The Envy"}
    eng = room.RoomEngine(Singer(), [], "base", {"shift": 1.0})
    wav, stats = eng.generate(brief, tmp_path)
    assert wav.exists() and stats["room"] and asked["engine_request"] == {"task_type": "lego", "track": "vocals", "shift": 1.0, "synth_model": "base"}
    assert (tmp_path / "under.mp3").exists() and asked["src_audio"].endswith("under.mp3")
    assert asked["duration_s"] < s.duration_s and "Starve the envy" in brief["lyrics"] and brief["room"]["bass"] == s.groove["bass"]
    assert brief["sound"]["lead"] == s.sound["lead"] and brief["shape"] == s.shape
    assert json.loads((tmp_path / "room.json").read_text())["sheet"]["title"] == "Starve The Envy"


def test_a_theme_without_a_song_costs_a_take_and_not_the_run(tmp_path):
    """2026-12-23: the third take had no song left in the book, and the ValueError ended the run."""
    with pytest.raises(room.NotGoodEnough, match="not in the songbook"):
        room.RoomEngine(None).generate({"id": "2026-12-26", "theme": "last-song"}, tmp_path / "take")


# ------------------------------------------- open sound, and Indian instruments (Anchit, 2026-12-23)
@pytest.fixture(scope="module")
def raga():
    """A short hard techno song with its players, parts kept apart."""
    s = write(seed=11, group="hardtech", shape="classic", want_s=60)
    keep, at, secs = {"verse": 8, "build": 8, "drop": 16, "break": 8, "build2": 4, "final": 8, "outro": 4}, 0, []
    for sec in s.sections:
        if sec.name in keep:
            sec.bars, sec.start = keep.pop(sec.name), at
            at += sec.bars
            secs.append(sec)
    s.sections = secs
    return s, mix.play(s, stems=True)


@pytest.mark.parametrize("which", ("short", "raga"))
def test_the_desk_no_longer_squares_off_the_peaks(which, request):
    songgate = pytest.importorskip("anchor.songgate")
    s, r = request.getfixturevalue(which)
    d = s.at("drop")
    a, b = (int(x * s.bar_s * mix.SR) for x in (d.start, d.start + d.bars))
    squared, punch = songgate.openness(r["mix"][a:b].mean(1)[::2], mix.SR // 2)
    assert squared <= 0.33 and punch >= 8.05, (squared, punch)


def test_the_limiter_turns_down_and_does_not_cut():
    t = np.arange(mix.SR) / mix.SR
    x = np.stack([2.0 * np.sin(2 * np.pi * 60 * t)] * 2, 1).astype(np.float32)
    y = mix.S.limit(x)
    assert np.abs(y).max() <= 0.921
    y = y[mix.SR // 2:, 0]
    spec = np.abs(np.fft.rfft(y * np.hanning(len(y))))
    assert spec[90 // 2 + 45:].max() < 0.03 * spec.max()                         # under 3 percent of overtones; tanh gives 25


@pytest.mark.parametrize("group,lane,has", (("hardtech", "", True), ("hardtech", "acidtechno", True), ("psy", "", True), ("rap", "", True), ("hiphop", "", False)))
def test_hard_acid_and_psy_are_written_in_a_raga(group, lane, has):
    for seed in range(8):
        s = write(seed=seed, group=group, lane=lane)
        assert bool(s.india) == has
        if has:
            r = india.RAGAS[s.india["raga"]]
            assert score.SCALES[s.scale] == r["scale"] and r["minor"]
            up = [b for a, b in zip(s.hook["degrees"], s.hook["degrees"][1:]) if b > a]
            assert not [d for d in up if d % 7 in r["skip_up"]]
            for line in (s.india["tabla"], s.india["tabla_b"]):
                assert not [1 for st, bol in line if bol == "ge" and st % 4 == 0]   # the left hand never sits on a kick
                assert [1 for _, bol in line if bol == "ge"]


def test_a_new_song_does_not_take_the_last_ones_raga_or_wind():
    past = []
    for i in range(12):
        s = write(seed=i, group="hardtech", past=past)
        assert not past or s.india["raga"] != past[0]["raga"] and s.india["wind"] != past[0]["wind"]
        past.insert(0, s.fingerprint())


def test_the_sitar_carries_the_drop_the_wind_sings_the_break_and_the_tabla_answers(raga):
    s, r = raga
    def loud(bus, name):
        sec = s.at(name)
        x = r["bus"][bus][int(sec.start * s.bar_s * mix.SR):int((sec.start + sec.bars) * s.bar_s * mix.SR)]
        return 10 * np.log10(np.mean(x ** 2) + 1e-12)
    kick = loud("kick", "drop")
    assert kick - 8 < loud("sitar", "drop") < kick                               # heard, and not over the kick
    assert loud("tabla", "drop") > kick - 12
    assert loud("wind", "break") > kick - 14 and loud("drone", "break") > -45


@pytest.mark.parametrize("gap", (8, 12, 16))
def test_a_tihai_is_one_phrase_three_times_and_lands_on_the_one(gap):
    t = india.tihai(gap)
    dha = [st for st, b in t if b == "dha"]
    assert len(dha) == 3 and dha[-1] == gap and dha[1] - dha[0] == dha[2] - dha[1]
    cut = [0] + [t.index((d, "dha")) + 1 for d in dha]
    phrases = [[(st - d, b) for st, b in t[a:z]] for a, z, d in zip(cut, cut[1:], dha)]
    assert phrases[0] == phrases[1] == phrases[2] and min(st for st, _ in t) >= 0


@pytest.mark.parametrize("kind,midi", [("sitar", m) for m in (50, 61, 67, 75, 81)] + [("bansuri", m) for m in (65, 71, 76, 84)]
                         + [("shehnai", m) for m in (62, 70, 78, 84)] + [("harmonium", m) for m in (48, 55, 61)])
def test_every_player_is_in_tune(kind, midi):
    hz = 440 * 2 ** ((midi - 69) / 12)
    x = india.note(kind, hz, 1.2, np.random.default_rng(1)).mean(1)[mix.SR // 4:]
    n = len(x)
    ac = np.fft.irfft(np.abs(np.fft.rfft(x * np.hanning(n), 2 * n)) ** 2)
    a, b = int(mix.SR / hz * 0.94), int(mix.SR / hz * 1.06) + 2
    k = a + int(np.argmax(ac[a:b]))
    p, q, r = ac[k - 1:k + 2]
    got = mix.SR / (k + 0.5 * (p - r) / (p - 2 * q + r))
    assert abs(1200 * np.log2(got / hz)) < 25


@pytest.mark.parametrize("name", ("na_o", "tun1", "tun2", "tun3"))
@pytest.mark.parametrize("sa", (262, 294, 330, 370, 415, 466))
def test_the_ringing_tabla_strokes_are_tuned_to_sa_or_a_fifth_from_it(name, sa, monkeypatch):
    bol = name[:3].rstrip("_")
    bol = "na" if bol.startswith("na") else "tun"
    monkeypatch.setitem(india.BOLS, bol, (name,))
    x = india.stroke(bol, np.random.default_rng(2), sa).mean(1)[mix.SR // 50:]
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)), 1 << 19))
    f = np.fft.rfftfreq(1 << 19, 1 / mix.SR)
    on = (f > 170) & (f < 480)
    semis = 12 * np.log2(f[on][spec[on].argmax()] / sa) % 12
    assert min(abs(semis - k) for k in (0, 5, 7, 12)) < 0.25


def test_the_run_keeps_the_ragas_way_up():
    for i in range(300):
        w = india.write("hard", True, random.Random(i))
        t, skip = w["taan"], india.RAGAS[w["raga"]]["skip_up"]
        assert not any(b > a and b % 7 in skip for a, b in zip(t, t[1:])), (w["raga"], t)


def test_holding_the_low_end_fills_the_gap_and_keeps_a_quiet_part_quiet():
    t = np.arange(8 * mix.SR) / mix.SR
    x = np.sin(2 * np.pi * 55 * t) * np.exp(-(t % 0.4) * 9) * np.where(t < 4, 0.05, 0.8)
    y = mix.S.hold(np.stack([x, x], 1).astype(np.float32), 0.5).mean(1)
    rms = lambda z, a, b: np.sqrt(np.mean(z[(t % 0.4 >= a) & (t % 0.4 < b) & (t > 5)] ** 2))      # noqa: E731
    assert rms(y, 0.2, 0.35) / rms(y, 0, 0.1) > 1.3 * rms(x, 0.2, 0.35) / rms(x, 0, 0.1)
    assert np.sqrt(np.mean(y[:3 * mix.SR] ** 2)) < 1.5 * np.sqrt(np.mean(x[:3 * mix.SR] ** 2))


def test_a_band_the_song_gate_would_refuse_goes_back_before_anyone_sings():
    from anchor.producer import room
    good = {"low_end_crest": 2.5, "section_changes": 9, "squared_peaks_pct": 0.1, "punch_db": 10.0}
    assert room.refused(good, True) == []
    assert [n["part"] for n in room.refused(good | {"low_end_crest": 3.0, "section_changes": 7}, True)] == ["sections", "groove"]
    assert room.refused(good | {"low_end_crest": 3.0}, False) == []


def test_every_recording_has_a_licence_line():
    folder = Path(india.__file__).with_name("samples")
    text = (folder / "LICENSES.md").read_text()
    for f in folder.glob("*.flac"):
        assert f"`{f.stem.split('_')[0]}_*`" in text, f.name
