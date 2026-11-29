"""No two posts next to each other share a thumbnail design (Anchit, 2026-11-29, with a screenshot
of the channel: "again similar thumbnails ... ensure no similar backgrounds or images or styles are
used for thumbnail art and videos - use unique always")."""
import itertools
from datetime import date, timedelta

import numpy as np
from PIL import Image

from anchor import thumbstyles, video
from anchor.unique import COVER_MIN_DISTANCE, cover_distance


def _art(tmp_path, seed=1):
    rng = np.random.default_rng(seed)
    a = np.zeros((600, 600, 3), np.uint8)
    for _ in range(14):
        x, y, r = rng.integers(0, 600, 3)
        yy, xx = np.ogrid[:600, :600]
        a[(xx - x) ** 2 + (yy - y) ** 2 < (r // 3 + 20) ** 2] = rng.integers(40, 255, 3)
    p = tmp_path / f"art{seed}.jpg"
    Image.fromarray(a).save(p)
    return p


def test_the_eight_designs_are_eight_different_pictures(tmp_path):
    """The same art and title in every design: each pair is as far apart as two different covers."""
    art = _art(tmp_path)
    frames = {s: thumbstyles.render(art, "Push Past The Red", "Warehouse Techno", tmp_path / f"{s}.jpg", s) for s in thumbstyles.STYLES}
    assert len(frames) == 8
    for a, b in itertools.combinations(frames, 2):
        assert cover_distance(frames[a], frames[b]) >= COVER_MIN_DISTANCE, (a, b, cover_distance(frames[a], frames[b]))
    for f in frames.values():
        assert Image.open(f).size == (1920, 1080)


def test_posts_next_to_each_other_never_share_a_design():
    """Three songs a day for a month, in the order the channel shows them: a design comes back
    only after at least five others, and all eight are used."""
    order = []
    for i in range(30):
        day = (date(2026, 11, 29) + timedelta(days=i)).isoformat()
        order += [thumbstyles.style_for({"id": d, "title": "x"}) for d in (day, f"{day}-2", f"{day}-3")]
    assert set(order) == set(thumbstyles.STYLES)
    for i, s in enumerate(order):
        assert s not in order[max(0, i - 5):i], (i, s, order[max(0, i - 5):i])


def test_a_redraw_moves_to_another_design_and_the_colours_come_from_the_art(tmp_path):
    b = {"id": "2026-11-29", "title": "x", "seed": 100, "art_seed": 100}
    assert thumbstyles.style_for({**b, "art_seed": 101}) != thumbstyles.style_for(b)
    one, two = thumbstyles.palette(Image.open(_art(tmp_path, 1))), thumbstyles.palette(Image.open(_art(tmp_path, 7)))
    assert one["main"] != two["main"]
    # the frame the video and the thumbnail are made from uses the designs
    out = video.frame_169(_art(tmp_path), {"id": "2026-11-30", "title": "Melt The Hours"}, "Hard Techno", "ANCHOR", tmp_path / "f.jpg")
    want = thumbstyles.render(_art(tmp_path), "Melt The Hours", "Hard Techno", tmp_path / "w.jpg", thumbstyles.style_for({"id": "2026-11-30"}),
                              flip=video.mirror_layout({"id": "2026-11-30", "title": "Melt The Hours"}))
    assert cover_distance(out, want) == 0
