"""Music engines.

``acestep_cpp`` runs ACE-Step 1.5 (MIT licence, commercial use allowed) through the
acestep.cpp GGML port on plain CPU - no GPU, no API key, no cost.
``fixture`` synthesises a simple techno loop; it exists for tests and dry runs only.
"""
from __future__ import annotations

import json
import os
import re
import time
import wave
from pathlib import Path

import numpy as np

from .config import env
from .util import log, run

SR = 48_000


# A track that "just stops" was never composed: asked for N seconds with no arrangement,
# the model renders N seconds of loop and runs out mid-bar. ACE-Step reads the lyrics field
# as the arrangement, so the sections are named there - and the last one is always an outro,
# which is what gives the track somewhere to land instead of a cliff.
#
# Each section also carries a performance direction, the way a Suno/ACE lyrics sheet does
# ("[Bridge - instruments drop out]"): the arranger is told what happens over time, not just
# handed a list of ingredients, which is what stops every bar sounding equally loud.
SECTION_DIRECTIONS = {
    "intro": "filtered kick alone, no sub bass yet, {t0} far back, tension only",
    "build": "hi-hats and {t1} enter, filter opening, pressure rising bar by bar",
    "drop": "full punchy kick, bouncing bassline in, {t1} on top, catchy main hook at peak energy, the whole room jumping",
    "breakdown": "kick out for eight to sixteen bars while the bassline, pads and {t2} keep rolling over a held chord, a playful tease of the hook, never silent",
    "build2": "snare roll and riser, every element pulled back in",
    "drop2": "bigger and bouncier than the first drop, everything at once",
    "outro": "kick and bass strip back slowly, filter closing, {t0} last, a smooth fade out",
}


# The shapes a full-length record can take. One is drawn per day (brief.make_brief), so
# consecutive records do not share a timeline even when the sound is close: the spectral
# sequence gate in unique.py measured 0.65 between two acid tracks cut to the same shape.
SHAPES = {
    "classic": ["intro", "build", "drop", "breakdown", "build2", "drop2", "outro"],
    "early": ["intro", "drop", "breakdown", "build2", "drop2", "outro"],            # the drop comes first
    "peak": ["intro", "build", "drop", "drop2", "breakdown", "drop2", "outro"],     # a long peak, a late breakdown
    "twice": ["intro", "build", "drop", "breakdown", "drop2", "build2", "drop2", "outro"],  # two returns
}


def section_names(duration_s: float, shape: str = "classic") -> list[str]:
    """The ordered section names (``build2``, ``drop2`` kept distinct) for a track of this length.

    Sizes are chosen so each section gets roughly 8-16 bars at this channel's tempo, which
    is how the genre is actually built: filtered intro, build, drop, breakdown, drop, outro.
    ``shape`` picks one of ``SHAPES`` for a full-length record (130-210 s).
    """
    if duration_s < 75:
        parts = ["intro", "drop", "outro"]
    elif duration_s < 130:
        parts = ["intro", "build", "drop", "breakdown", "outro"]
    elif duration_s < 210:
        parts = SHAPES.get(shape, SHAPES["classic"])
    else:
        parts = ["intro", "build", "drop", "breakdown", "build2", "drop2", "breakdown",
                 "drop2", "outro"]
    return list(parts)


ENERGY_CURVES = {
    "rave": {
        "intro": 0.30, "build": 0.55, "drop": 1.00, "breakdown": 0.60,
        "build2": 0.78, "drop2": 1.00, "outro": 0.35,
    },
    "peak": {
        "intro": 0.55, "build": 0.82, "drop": 1.00, "breakdown": 0.72,
        "build2": 0.92, "drop2": 1.00, "outro": 0.45,
    },
    "minimal": {
        "intro": 0.18, "build": 0.32, "drop": 0.55, "breakdown": 0.35,
        "build2": 0.45, "drop2": 0.62, "outro": 0.15,
    },
}

# Energy is genre-specific, then rotates within that genre so consecutive drops do not
# all use the same loudness trajectory. This changes dynamics without borrowing another
# genre's drum, bass or melodic vocabulary.
DNA_MATRIX = {
    "hardtech": {"energy": ("peak", "rave")},
    "psy": {"energy": ("rave", "minimal")},
    "rap": {"energy": ("peak", "rave")},
    "hiphop": {"energy": ("minimal", "peak")},
}


def pick_energy(group: str, r, recent: tuple[str, ...] | list[str] = ()) -> str:
    options = DNA_MATRIX.get(group, {"energy": ("rave", "peak")})["energy"]
    fresh = [item for item in options if item not in recent]
    return r.choice(fresh or list(options))


def energy_summary(energy_type: str) -> str:
    return {
        "rave": "restrained intro, rising build, peak drop, breathing breakdown, second drop peak, fading outro",
        "peak": "high-energy rise, sustained drop, brief breakdown reset, final second drop peak, strong fade",
        "minimal": "low pulse, gradual build, controlled drop, spacious breakdown, restrained second drop, fade",
    }.get(energy_type, "rising build, peak drop, breathing breakdown, final peak and fade")


def arrangement(duration_s: float, textures: tuple[str, ...] = (), shape: str = "classic",
                energy_type: str = "rave") -> list[tuple[str, str]]:
    """The ordered sections for a track, with its genre-specific energy intensity."""
    parts = section_names(duration_s, shape)
    tex = list(textures) or ["noise", "percussion", "drone"]
    while len(tex) < 3:
        tex.append(tex[-1])
    fill = {"t0": tex[0], "t1": tex[1], "t2": tex[2]}
    curve = ENERGY_CURVES.get(energy_type, ENERGY_CURVES["rave"])
    final_arr = []
    for name in parts:
        intensity = curve.get(name, curve.get(name.rstrip("2"), 0.5))
        direction = SECTION_DIRECTIONS[name.rstrip("2")].format(**fill)
        final_arr.append((name, f"{direction} (energy intensity {intensity:.0%})"))
    return final_arr


def structure(duration_s: float, textures: tuple[str, ...] = (), shape: str = "classic") -> str:
    """The lyrics-field arrangement: one bracketed section per line, direction attached."""
    # bare tags only: the planner sings any words written into a tag (2026-10-25), so the
    # per-section directions stay out of the sheet; arc() puts the shape into the caption
    from .brief import section_tag
    return "\n".join(f"[{section_tag(tag.rstrip('2'))}]" for tag, _direction in arrangement(duration_s, textures, shape))


def arc(duration_s: float, textures: tuple[str, ...] = (), shape: str = "classic",
        energy_type: str = "rave") -> str:
    """The arrangement as one line of prose for the style prompt.

    The lyrics field carries the full per-section directions; the caption only needs the
    shape, so the encoder's budget goes on sound rather than on repeating the sheet.
    """
    steps = arrangement(duration_s, textures, shape, energy_type)
    tags = " -> ".join(tag.rstrip("2") for tag, _ in steps)
    levels = ENERGY_CURVES.get(energy_type, ENERGY_CURVES["rave"])
    curve = " -> ".join(f"{levels.get(tag, levels.get(tag.rstrip('2'), 0.5)):.0%}" for tag, _ in steps)
    return f"Arrangement: {tags}; energy curve {curve}"


def _has_words(sheet: str) -> bool:
    """True when the lyrics sheet has lines other than bracketed section tags."""
    return any(line.strip() and not line.strip().startswith("[") for line in sheet.splitlines())


class AceStepCpp:
    name = "acestep_cpp"
    # Free and open source; the daily run builds the binary and downloads the models after
    # it has decided the day can be made, so can-make treats it as ready before that.
    built_in_run = True
    # it honours brief["src_audio"] and brief["engine_request"]: a vocal over a finished backing
    sings_over = True

    def __init__(self, bin_dir: str | Path, models_dir: str | Path, dit_model: str,
                 lm_model: str | None, steps: int = 8, shift: float = 3.0,
                 guidance: float = 1.0, threads: int | None = None,
                 vae_chunk: int = 512, timeout_s: int = 10000, ref_dir: str | Path | None = None,
                 ref_groups: dict | None = None):
        # absolute: the binaries run with cwd set to the drop folder, so a relative
        # path here would resolve against that folder instead of the repo
        self.bin_dir = Path(bin_dir).expanduser().resolve()
        self.models_dir = Path(models_dir).expanduser().resolve()
        self.dit_model = dit_model if dit_model.endswith(".gguf") else dit_model + ".gguf"
        self.lm_model = None
        if lm_model:
            self.lm_model = lm_model if lm_model.endswith(".gguf") else lm_model + ".gguf"
        self.steps = steps
        self.shift = shift
        self.guidance = float(guidance)
        self.threads = threads or os.cpu_count() or 2
        self.vae_chunk = vae_chunk
        self.timeout_s = timeout_s
        # Anchit's own Suno songs as the timbre reference (Anchit, 2026-10-31: "songs need to be
        # improved much more"): ace-synth --ref-audio conditions the DiT on the tone of a record
        # he made and likes, while the melody, words and arrangement stay the song's own
        self.ref_dir = Path(ref_dir).expanduser() if ref_dir else None
        # genre group -> parts of the reference file names that belong to it (None: any file)
        self.ref_groups = {k: tuple(v) for k, v in ref_groups.items()} if ref_groups is not None else None

    def check(self) -> None:
        missing = [str(p) for p in (self.bin_dir / "ace-synth", self.models_dir / self.dit_model)
                   if not p.exists()]
        if self.lm_model:
            for p in (self.bin_dir / "ace-lm", self.models_dir / self.lm_model):
                if not p.exists():
                    missing.append(str(p))
        if missing:
            raise FileNotFoundError("acestep.cpp not ready, missing: " + ", ".join(missing))

    def request(self, brief: dict) -> dict:
        req = {
            # the short caption the model was trained to read (brief.ENGINE_CAPTION_MAX); the long
            # nine-layer one stays in the brief for the ledger and the planner's negative list
            "caption": brief.get("engine_caption") or brief["caption"],
            "lyrics": brief.get("lyrics") or structure(float(brief["duration_s"])),
            "bpm": max(140, min(300, int(brief["bpm"]))),
            "duration": float(brief["duration_s"]),
            "keyscale": brief["key"],
            "timesignature": "4",
            # the sheet carries whispers and chants (brief.vocal_sheet): English words
            "vocal_language": "en" if _has_words(brief.get("lyrics") or "") else "unknown",
            "seed": int(brief["seed"]),
            "inference_steps": self.steps,
            # CFG is what makes the model actually follow the caption. The turbo DiT is
            # distilled and silently clamps this to 1.0, which is why "acid" came out as
            # generic techno no matter how the prompt was written; the sft DiT honours it.
            "guidance_scale": float(self.guidance),
            "shift": self.shift,
            # Keep our exact curated 512-char engine_caption and BPM/keyscale instead of letting
            # ace-lm rewrite them into generic CoT prose or drift off-key (2026-12-02 audit).
            "use_cot_caption": False,
            "use_cot_metas": False,
            "output_format": "wav16",
            "synth_model": self.dit_model,
        }
        if self.lm_model:
            req["lm_model"] = self.lm_model
            req["lm_negative_prompt"] = brief.get("negative", "")
        # e.g. {"task_type": "lego", "track": "vocals", "synth_model": "..."}, with brief["src_audio"]
        req.update(brief.get("engine_request") or {})
        for key in ("synth_model", "lm_model"):         # the engine finds models by file name
            if req.get(key) and not req[key].endswith(".gguf"):
                req[key] += ".gguf"
        return req

    def reference(self, brief: dict) -> Path | None:
        """The reference song for this take: one of the files in ``ref_dir``, picked by the
        take's seed. Odd attempts render unconditioned so the model generates fresh original beats
        instead of cloning the same reference groove on every take."""
        if int(brief.get("attempt") or 0) % 2 == 1:
            return None
        if not self.ref_dir or not self.ref_dir.is_dir():
            return None
        refs = sorted(p for p in self.ref_dir.iterdir() if p.suffix.lower() in (".mp3", ".wav", ".flac"))
        if self.ref_groups is not None:
            # only songs of the take's own genre group; a group with none renders without one
            keys = self.ref_groups.get(brief.get("genre_group") or "", ())
            refs = [p for p in refs if any(k in p.name for k in keys)]
        return refs[int(brief["seed"]) % len(refs)] if refs else None

    def generate(self, brief: dict, out_dir: Path) -> tuple[Path, dict]:
        self.check()
        out_dir.mkdir(parents=True, exist_ok=True)
        request = self.request(brief)
        stats: dict = {"engine": self.name, "threads": self.threads, "steps": request["inference_steps"],
                       "model": request["synth_model"], "guidance": request["guidance_scale"]}
        proc_env = {**os.environ, "ACE_THREADS": str(self.threads)}
        req_path = out_dir / "gen.json"
        req_path.write_text(json.dumps(request, indent=2))
        synth_input = req_path.name
        started = time.monotonic()
        if self.lm_model:
            proc = run([self.bin_dir / "ace-lm", "--models", self.models_dir, "--request", req_path.name],
                       cwd=out_dir, env=proc_env, timeout=self.timeout_s)
            (out_dir / "ace-lm.log").write_text(proc.stdout)
            stats["lm_ms"] = _ms(proc.stdout, r"\[Ace-LM\] Total (\d+)ms")
            synth_input = "gen0.json"
            if not (out_dir / synth_input).exists():
                raise RuntimeError("ace-lm finished but gen0.json was not written")
        ref = self.reference(brief)
        if ref:
            stats["ref_audio"] = ref.name
            log(f"acestep.cpp: timbre reference {ref.name}")
        proc = run([self.bin_dir / "ace-synth", "--models", self.models_dir, "--request", synth_input,
                    "--vae-chunk", str(self.vae_chunk), "--vae-overlap", "64",
                    *(["--ref-audio", str(ref)] if ref else []),
                    *(["--src-audio", str(Path(brief["src_audio"]).resolve())] if brief.get("src_audio") else [])],
                   cwd=out_dir, env=proc_env, timeout=self.timeout_s)
        (out_dir / "ace-synth.log").write_text(proc.stdout)
        stats["dit_ms"] = _ms(proc.stdout, r"\[DiT-Generate\] Total: ([\d.]+) ms")
        stats["vae_ms"] = _ms(proc.stdout, r"Decode: ([\d.]+) ms")
        stats["total_s"] = round(time.monotonic() - started, 1)
        wav = out_dir / (Path(synth_input).stem + "0.wav")
        if not wav.exists():
            candidates = sorted(out_dir.glob("*.wav"))
            if not candidates:
                raise RuntimeError("ace-synth finished but no WAV was written")
            wav = candidates[-1]
        log(f"acestep.cpp done in {stats['total_s']}s -> {wav.name}")
        return wav, stats


def _ms(text: str, pattern: str) -> float | None:
    m = re.findall(pattern, text)
    return round(float(m[-1])) if m else None


class FixtureEngine:
    """Deterministic synthetic techno for tests (kick, rumble, hats, clap, acid line)."""
    name = "fixture"

    def generate(self, brief: dict, out_dir: Path) -> tuple[Path, dict]:
        out_dir.mkdir(parents=True, exist_ok=True)
        wav = out_dir / "fixture.wav"
        audio = synth_techno(float(brief["duration_s"]), int(brief["bpm"]), int(brief["seed"]))
        write_wav(wav, audio)
        return wav, {"engine": self.name, "total_s": 0.0}


def synth_techno(duration: float, bpm: int, seed: int) -> np.ndarray:
    rs = np.random.default_rng(seed)
    n = int(duration * SR)
    t_beat = 60.0 / bpm
    out = np.zeros(n, dtype=np.float64)

    def place(sample: np.ndarray, at: float, gain: float = 1.0) -> None:
        i = int(at * SR)
        if i >= n:
            return
        j = min(n, i + len(sample))
        out[i:j] += gain * sample[: j - i]

    tk = np.arange(int(0.35 * SR)) / SR
    kick = np.sin(2 * np.pi * (45 * tk + 180 * (1 - np.exp(-tk * 30)) / 30)) * np.exp(-tk * 9)
    kick = np.tanh(kick * 4.0)
    th = np.arange(int(0.05 * SR)) / SR
    hat = rs.standard_normal(len(th)) * np.exp(-th * 90)
    hat = np.diff(hat, prepend=0.0)
    tc = np.arange(int(0.18 * SR)) / SR
    clap = rs.standard_normal(len(tc)) * np.exp(-tc * 25)
    beats = int(duration / t_beat)
    # drawn from a second generator so the drums above stay exactly what they were: each test
    # song has its own lead and shape, so two test songs are two different records (the art
    # gate, anchor/pipeline.py, rightly refuses to give two identical records new art)
    rv = np.random.default_rng(seed + 7_919)
    lead_hz = 220 * 2 ** (rv.integers(0, 24) / 12)
    stab_steps = rv.random(int(rv.integers(3, 8))) > 0.45
    stab_bars = rv.random(int(rv.integers(2, 6))) > 0.3
    shape_rate, shape_phase = rv.uniform(0.15, 0.9), rv.uniform(0, 6.28)
    for b in range(beats):
        at = b * t_beat
        bar = b // 4
        intro = bar < 8
        outro = at > duration - 8 * 4 * t_beat
        if not intro or bar % 2 == 0:
            place(kick, at, 0.9 if not (intro or outro) else 0.55)
        place(hat, at + t_beat / 2, 0.25)
        if b % 2 == 1 and not intro:
            place(clap, at, 0.35)
        if not intro and not outro:
            tb = np.arange(int(t_beat / 2 * SR)) / SR
            freq = 55 * (2 ** (rs.integers(0, 4) * 3 / 12))
            place(np.tanh(3 * np.sin(2 * np.pi * freq * tb)) * np.exp(-tb * 6), at + t_beat / 2, 0.35)
        if not intro and not outro and stab_bars[bar % len(stab_bars)] and stab_steps[b % len(stab_steps)]:
            ts = np.arange(int(t_beat * 0.4 * SR)) / SR
            place(np.sign(np.sin(2 * np.pi * lead_hz * ts)) * np.exp(-ts * 9), at, 0.12)
    # the record's own shape over the bars (where it swells and thins)
    bars_n = max(1, beats // 4)
    out *= np.interp(np.arange(n) / SR / (4 * t_beat), np.arange(bars_n + 1),
                     0.75 + 0.25 * np.sin(np.arange(bars_n + 1) * shape_rate + shape_phase))
    peak = np.max(np.abs(out)) or 1.0
    mono = 0.8 * out / peak
    stereo = np.stack([mono, np.roll(mono, 24)], axis=1)
    return stereo.astype(np.float32)


def write_wav(path: Path, audio: np.ndarray, sr: int = SR) -> None:
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(audio.shape[1] if audio.ndim == 2 else 1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


class Fallback:
    """Try the first engine; on its own error (missing key, API failure), use the second.

    A QC failure is not an engine error: that comes back as a normal result and the
    pipeline retries with a new seed as before.
    """
    def __init__(self, primary, secondary):
        self.primary, self.secondary = primary, secondary
        self.name = f"{primary.name}->{secondary.name}"

    def generate(self, brief: dict, out_dir):
        try:
            self.primary.check()
            return self.primary.generate(brief, out_dir)
        except Exception as exc:                          # noqa: BLE001 - any engine failure
            log(f"{self.primary.name} unavailable ({str(exc)[:160]}); falling back to {self.secondary.name}")
            wav, stats = self.secondary.generate(brief, out_dir)
            stats["fallback_from"] = self.primary.name
            stats["fallback_reason"] = str(exc)[:200]
            return wav, stats


def engine_chain(profile_music: dict, name: str | None = None) -> list[str]:
    """The engines to try, in order. ``[music] engines`` names the whole chain; the older
    ``engine`` + ``fallback_engine`` pair still works. Naming one engine (the --engine flag
    or ANCHOR_ENGINE) starts the chain there."""
    chain = list(profile_music.get("engines") or
                 [n for n in (profile_music.get("engine", "acestep_cpp"), profile_music.get("fallback_engine")) if n])
    name = name or env("ANCHOR_ENGINE")
    if name:
        chain = chain[chain.index(name):] if name in chain else [name]
    return list(dict.fromkeys(chain))


def one_engine(profile_music: dict, name: str):
    if name == "fixture":
        return FixtureEngine()
    if name == "elevenlabs":
        from .elevenlabs import ElevenLabsEngine
        return ElevenLabsEngine(model=profile_music.get("elevenlabs_model", "music_v2_5"))
    if name == "lyria":
        from .lyria import LyriaEngine
        return LyriaEngine(wav=bool(profile_music.get("lyria_wav", False)))
    if name == "acestep_cpp":
        profile_music = renderer_settings(profile_music)
        common = dict(
            dit_model=profile_music["dit_model"],
            lm_model=profile_music.get("lm_model") if env("ANCHOR_USE_LM", "1") != "0" else None,
            steps=int(profile_music.get("steps", 8)),
            shift=float(profile_music.get("shift", 3.0)),
            guidance=float(profile_music.get("guidance", 1.0)),
            threads=int(env("ACE_THREADS", "0") or 0) or None,
            vae_chunk=int(env("ANCHOR_VAE_CHUNK", "512")),
            timeout_s=int(env("ANCHOR_ENGINE_TIMEOUT", "10000")),
            ref_dir=env("ANCHOR_REF_DIR", "") or profile_music.get("ref_dir") or None,
            ref_groups=profile_music.get("ref_groups"),
        )
        if env("ANCHOR_RENDERER", "") == "cloud_gpu":
            from .cloud_gpu import CloudGpuEngine
            return CloudGpuEngine(ref_urls=profile_music.get("reference_songs") or [], **common)
        return AceStepCpp(
            bin_dir=env("ACESTEP_BIN", "vendor/acestep.cpp/build"),
            models_dir=env("ACESTEP_MODELS", "vendor/models"),
            **common,
        )
    raise ValueError(f"unknown music engine {name!r}")


def renderer_settings(profile_music: dict, renderer: str | None = None) -> dict:
    """The music settings for the machine this run renders on. ``[music.renderers.<name>]``
    (ANCHOR_RENDERER) replaces the model and sampler lines of ``[music]``: the Mac's GPU runs
    the 4B XL DiT with the 4B planner at 50 steps (Anchit, 2026-10-29: "use the Mac GPU"), the
    GitHub CPU runs the same XL DiT at 8 steps with the 0.6B planner (2026-11-28: measured
    5.8x less DiT time a take than the 2B SFT at 32 steps it used before)."""
    renderer = renderer or env("ANCHOR_RENDERER", "")
    over = (profile_music.get("renderers") or {}).get(renderer) if renderer else None
    if renderer and over is None:
        raise ValueError(f"unknown renderer {renderer!r}; [music.renderers] has {sorted(profile_music.get('renderers') or {})}")
    return {**profile_music, **(over or {})}


def get_engine(profile_music: dict, name: str | None = None):
    """The first engine of the chain, falling back along it: an engine without its key or
    whose service fails hands the day to the next one, so a drop always ships."""
    engines = [one_engine(profile_music, n) for n in engine_chain(profile_music, name)]
    engine = engines[-1]
    for primary in reversed(engines[:-1]):
        engine = Fallback(primary, engine)
    return engine
