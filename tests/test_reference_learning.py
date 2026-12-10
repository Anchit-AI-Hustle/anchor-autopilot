from pathlib import Path
import json
import numpy as np
from anchor import unique, audio
from anchor.config import load_profile

def test_four_reference_fingerprints_and_titles(monkeypatch, tmp_path):
    root = Path(unique.__file__).resolve().parent.parent / "artist" / "reference"
    m = json.loads((root / "measures.json").read_text())
    assert set(m) == {"lucky-drawer", "built-through-the-fire", "lost", "the-vibe"}
    assert all(m[k]["silence_holes"] == 0 for k in m)
    for k in m:
        with np.load(root / (k + ".npz"), allow_pickle=False) as z:
            assert np.isfinite(z["env"]).all() and np.isfinite(z["seq"]).all()
    with np.load(root / "lucky-drawer.npz") as z:
        fingerprint = {k: z[k] for k in ("env", "seq")}
    monkeypatch.setattr(unique, "released_prints", lambda *a: {})
    monkeypatch.setattr(unique, "prints", lambda *a: fingerprint)
    monkeypatch.setattr(audio, "decode", lambda *a: np.zeros((8, 2)))
    score, nearest, scores = unique.check_audio(tmp_path / "x.wav", tmp_path / "catalog.json", tmp_path)
    assert nearest == "reference-lucky-drawer" and score > .99 and unique.is_same_record(scores)
    assert {"Lucky Drawer", "Built Through the Fire", "Lost", "The Vibe"} <= set(load_profile().artist["existing_titles"])

def test_choreography_tracks_local_kicks_and_changes_pose():
    from anchor import choreography as c
    sr=8000
    mono=np.zeros(sr*4,dtype=np.float32)
    for t in [.05,.55,1.07,1.55,2.05,2.55,3.07,3.55]:
        j=int(t*sr); mono[j:j+80]=1
    beats=c.beat_times(mono,sr,120,.05)
    assert np.all(np.diff(beats)>0)
    assert abs(beats[np.argmin(abs(beats-1.07))]-1.07)<.03
    img=np.zeros((180,320,4),dtype=np.uint8)
    a=c.character(img,0.,1.,(100,200,255),"hologram")
    b=c.character(img,0.5,1.,(100,200,255),"hologram")
    assert a.shape==img.shape and np.any(a!=b)
