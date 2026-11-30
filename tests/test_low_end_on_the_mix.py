"""The low-end balance holds on what ships (2026-11-30: Talk Is Smoke and Saddle The Beast went out
at 0.84 and 0.82 of their energy under 150 Hz against a limit of 0.78, because the balance ran on the
raw take and sitting the drums under the lead then gave the bass a bigger share again)."""
import numpy as np

from anchor import craft, pipeline
from anchor.music import write_wav


def _boomy(sr=craft.SR, s=6):
    t = np.arange(sr * s) / sr
    x = 0.35 * np.sin(2 * np.pi * 55 * t) + 0.12 * np.sin(2 * np.pi * 880 * t) + 0.1 * np.sin(2 * np.pi * 3000 * t)
    return np.stack([x, x], axis=1).astype(np.float32)


def test_a_bass_heavy_mix_is_written_back_in_balance(tmp_path):
    src, dst = tmp_path / "mixed.wav", tmp_path / "low.wav"
    write_wav(src, _boomy())
    info = craft.balance_low_file(src, dst)
    assert info["low_share"] > craft.LOW_LIMIT and info["cut_db"] > 0 and dst.exists()
    assert info["after"] <= craft.LOW_LIMIT


def test_a_mix_in_balance_is_left_alone(tmp_path):
    src, dst = tmp_path / "mixed.wav", tmp_path / "low.wav"
    x = _boomy()
    x[:, :] = (x * 0 + 0.3 * np.sin(2 * np.pi * 880 * np.arange(len(x)) / craft.SR)[:, None]).astype(np.float32)
    write_wav(src, x)
    info = craft.balance_low_file(src, dst)
    assert info["cut_db"] == 0.0 and not dst.exists()


def test_the_low_end_is_balanced_after_the_drums_and_before_the_master():
    import inspect
    body = inspect.getsource(pipeline.master_take)
    assert body.index("mixbalance.balance(enhanced, balanced") < body.index("craft.balance_low_file") < body.index("loud = master(")
    assert "low_fix_drum_cut_db" in body
    # a take the low-end balance would push over the gate's noise line keeps its mix
    assert "now > limit >= was" in body and "enhanced = before_low" in body
