"""Eight thumbnail designs, so no two posts next to each other look alike.

Anchit, 2026-11-29 (with a screenshot of the channel): "again similar thumbnails ... ensure we
maintain uniqueness in each and every post - even the album art - ensure no similar backgrounds or
images or styles are used for thumbnail art and videos - use unique always". Every thumbnail was the
one hologram design: a cyan square over an emitter, the same title block, the art only a blurred
backdrop. The art was new each time and the page still looked like one picture repeated.

Now the design itself changes from post to post (``style_for``: the day and the slot walk through
the designs, so a design comes back only after all the others) and the colours come from the song's
own picture (``palette``), not one fixed cyan. The 16:9 video is drawn over the same frame, so it
changes with it. The designs:

  bleed     the art fills the frame, the title low on the left
  split     the art on one half, a flat colour panel with the title on the other
  centre    the art dimmed, the title huge in the middle with a colour outline
  disc      the art as a round record on a flat colour field
  diagonal  a slanted dark panel across the art
  band      the art sharp, one colour band across it carrying the title in dark type
  frame     the art as a tilted print with a thick colour border on a dark field
  duotone   the art in two colours, the title as labels
"""
from __future__ import annotations

import zlib
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .config import FONTS

W, H = 1920, 1080
STYLES = ("bleed", "split", "centre", "disc", "diagonal", "band", "frame", "duotone")


def style_for(brief: dict) -> str:
    """The design of a post. A daily song walks through the designs by its date and slot, and a
    redraw (the uniqueness gate) moves to the next one; anything else is set by its title."""
    drop = str(brief.get("id") or brief.get("date") or "")
    try:
        day = date.fromisoformat(drop[:10]).toordinal()
        slot = int(drop[11:] or 1) if len(drop) > 10 else 1
        base = day * 3 + slot           # three steps a day: the slots of two days never line up
    except ValueError:
        base = zlib.crc32(str(brief.get("title") or "").encode())
    variant = 0
    if brief.get("art_seed") is not None and brief.get("seed") is not None:
        variant = int(brief["art_seed"]) - int(brief["seed"])
    return STYLES[(base + variant) % len(STYLES)]


def _lum(c) -> float:
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def palette(art: Image.Image) -> dict:
    """The colours of this post, from the song's own picture: its strongest colour made vivid
    (``main``), a second one far from it (``second``), and a dark of the same hue (``dark``)."""
    import colorsys
    small = art.convert("RGB").resize((64, 64))
    cols = sorted(small.quantize(6).convert("RGB").getcolors(4096) or [(1, (120, 200, 220))], reverse=True)
    rgb = [c for _, c in cols]

    def vivid(c, v=0.95, s_min=0.6):
        h, s, _ = colorsys.rgb_to_hsv(*(x / 255 for x in c))
        return tuple(int(x * 255) for x in colorsys.hsv_to_rgb(h, max(s, s_min), v))

    sat = sorted(rgb, key=lambda c: -colorsys.rgb_to_hsv(*(x / 255 for x in c))[1])
    main = vivid(sat[0])
    h0 = colorsys.rgb_to_hsv(*(x / 255 for x in main))[0]
    far = max(sat, key=lambda c: min(abs(colorsys.rgb_to_hsv(*(x / 255 for x in c))[0] - h0),
                                     1 - abs(colorsys.rgb_to_hsv(*(x / 255 for x in c))[0] - h0)))
    second = vivid(far, 0.9, 0.5)
    if far == sat[0]:
        second = tuple(int(x * 255) for x in colorsys.hsv_to_rgb((h0 + 0.45) % 1, 0.7, 0.95))
    dark = tuple(int(x * 255) for x in colorsys.hsv_to_rgb(h0, 0.55, 0.13))
    return {"main": main, "second": second, "dark": dark}


def _font(size: int, mono: bool = False):
    return ImageFont.truetype(str(FONTS / ("JetBrainsMono-Bold.ttf" if mono else "Anton.ttf")), size)


def _fill(art: Image.Image, w: int, h: int) -> Image.Image:
    return ImageOps.fit(art.convert("RGB"), (w, h), Image.LANCZOS)


def _fit(d: ImageDraw.ImageDraw, title: str, width: int, height: int, big: int = 300, small: int = 110):
    """The title in the largest size that fits ``width`` x ``height``, on one to three lines."""
    words = title.upper().split()
    best = None
    for n in (1, 2, 3):
        if n > len(words):
            break
        # split into n lines of even length
        lines, per, cur = [], len(" ".join(words)) / n, []
        for wd in words:
            if cur and len(" ".join([*cur, wd])) > per + 2 and len(lines) < n - 1:
                lines.append(" ".join(cur))
                cur = []
            cur.append(wd)
        lines.append(" ".join(cur))
        size = big
        while size > small and (max(d.textlength(l, font=_font(size)) for l in lines) > width or len(lines) * size * 1.02 > height):
            size -= 8
        if best is None or size > best[1]:
            best = (lines, size)
    return best


def _title(img: Image.Image, title: str, sub: str, box: tuple[int, int, int, int], *, ink=(255, 255, 255), sub_ink=(255, 255, 255),
           align: str = "left", stroke=None, plate=None, big: int = 300) -> None:
    d = ImageDraw.Draw(img)
    x0, y0, x1, y1 = box
    sub_size = 78
    lines, size = _fit(d, title, x1 - x0, y1 - y0 - sub_size - 40, big)
    f, fs = _font(size), _font(sub_size)
    while d.textlength(sub.upper(), font=fs) > x1 - x0 and fs.size > 48:
        fs = _font(fs.size - 4)
    line_h = int(size * 1.02)
    block = len(lines) * line_h + 30 + fs.size
    y = y0 + (y1 - y0 - block) // 2

    def xof(text, font):
        w = d.textlength(text, font=font)
        return x0 if align == "left" else x1 - w if align == "right" else x0 + (x1 - x0 - w) // 2

    for i, line in enumerate(lines):
        x, yy = xof(line, f), y + i * line_h
        if plate:
            d.rectangle([x - 22, yy + int(size * 0.12), x + d.textlength(line, font=f) + 22, yy + int(size * 1.08)], fill=plate)
        d.text((x, yy), line, font=f, fill=ink, stroke_width=10 if stroke else 0, stroke_fill=stroke)
    yy = y + len(lines) * line_h + 30
    x = xof(sub.upper(), fs)
    if plate:
        d.rectangle([x - 16, yy + 4, x + d.textlength(sub.upper(), font=fs) + 16, yy + fs.size + 18], fill=sub_ink)
        d.text((x, yy), sub.upper(), font=fs, fill=plate)
    else:
        d.text((x, yy), sub.upper(), font=fs, fill=sub_ink, stroke_width=4 if stroke else 0, stroke_fill=(0, 0, 0))


def _shade(img: Image.Image, box, alpha: int) -> None:
    veil = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(veil).rectangle(box, fill=(0, 0, 0, alpha))
    img.alpha_composite(veil.filter(ImageFilter.GaussianBlur(60)))


def render(cover: Path, title: str, sub: str, out: Path, style: str, flip: bool = False) -> Path:
    """Draw one thumbnail (1920x1080) in ``style``. ``flip`` puts the title on the other side."""
    art = Image.open(cover).convert("RGB")
    pal = palette(art)
    main, second, dark = pal["main"], pal["second"], pal["dark"]
    side = "right" if flip else "left"
    if style == "bleed":
        img = _fill(art, W, H).convert("RGBA")
        _shade(img, [0, 420, W, H + 200], 215)
        ImageDraw.Draw(img).rectangle([90, 470, 90 + 260, 486] if not flip else [W - 350, 470, W - 90, 486], fill=main)
        _title(img, title, sub, (90, 500, W - 90, H - 60), sub_ink=main, align=side, stroke=(0, 0, 0))
    elif style == "split":
        img = Image.new("RGBA", (W, H), (*dark, 255))
        half = _fill(art, 1040, H)
        img.paste(half, (W - 1040, 0) if not flip else (0, 0))
        edge = W - 1040 if not flip else 1040
        ImageDraw.Draw(img).rectangle([edge - 9, 0, edge + 9, H], fill=main)
        box = (80, 80, W - 1040 - 70, H - 80) if not flip else (1040 + 70, 80, W - 80, H - 80)
        _title(img, title, sub, box, sub_ink=main, big=260)
    elif style == "centre":
        img = _fill(art, W, H).filter(ImageFilter.GaussianBlur(3)).convert("RGBA")
        img.alpha_composite(Image.new("RGBA", (W, H), (0, 0, 0, 150)))
        _title(img, title, sub, (120, 110, W - 120, H - 110), align="centre", stroke=tuple(int(c * 0.55) for c in main), sub_ink=main, big=340)
    elif style == "disc":
        img = Image.new("RGBA", (W, H), (*tuple(int(c * 0.72) for c in second), 255))
        d = 940
        disc = _fill(art, d, d)
        mask = Image.new("L", (d, d), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, d, d], fill=255)
        cx = W - d - 70 if not flip else 70
        ImageDraw.Draw(img).ellipse([cx - 16, 70 - 16, cx + d + 16, 70 + d + 16], fill=dark)
        img.paste(disc, (cx, 70), mask)
        ImageDraw.Draw(img).ellipse([cx + d // 2 - 46, 70 + d // 2 - 46, cx + d // 2 + 46, 70 + d // 2 + 46], fill=dark)
        box = (80, 80, cx - 60, H - 80) if not flip else (cx + d + 60, 80, W - 80, H - 80)
        ink = (10, 10, 12) if _lum(tuple(int(c * 0.72) for c in second)) > 125 else (255, 255, 255)
        _title(img, title, sub, box, ink=ink, sub_ink=dark if ink[0] < 50 else main, big=260)
    elif style == "diagonal":
        flip = not flip                      # the slanted panel sits where the disc design has its record
        side = "right" if flip else "left"
        img = _fill(art, W, H).convert("RGBA")
        panel = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        pts = [(0, 0), (1180, 0), (860, H), (0, H)] if not flip else [(W, 0), (W - 1180, 0), (W - 860, H), (W, H)]
        ImageDraw.Draw(panel).polygon(pts, fill=(*dark, 242))
        img.alpha_composite(panel)
        line = [(1180, 0), (1196, 0), (876, H), (860, H)] if not flip else [(W - 1180, 0), (W - 1196, 0), (W - 876, H), (W - 860, H)]
        ImageDraw.Draw(img).polygon(line, fill=main)
        box = (80, 80, 880, H - 80) if not flip else (W - 880, 80, W - 80, H - 80)
        _title(img, title, sub, box, sub_ink=main, align=side, big=250)
    elif style == "band":
        img = ImageOps.mirror(_fill(art, W, H)).convert("RGBA")
        y0, y1 = (60, 480) if not flip else (560, 980)
        ImageDraw.Draw(img).rectangle([0, y0, W, y1], fill=main)
        ink = (10, 10, 12) if _lum(main) > 110 else (255, 255, 255)
        _title(img, title, sub, (90, y0 + 6, W - 90, y1 - 6), ink=ink, sub_ink=ink, align="centre", big=250)
    elif style == "frame":
        img = Image.new("RGBA", (W, H), (*dark, 255))
        size = 820
        pic = ImageOps.expand(_fill(art, size, size), border=26, fill=main).convert("RGBA").rotate(-5 if not flip else 5, expand=True, resample=Image.BICUBIC)
        px = 110 if not flip else W - pic.width - 110
        img.alpha_composite(pic, (px, (H - pic.height) // 2))
        box = (px + pic.width + 60, 80, W - 80, H - 80) if not flip else (80, 80, px - 60, H - 80)
        _title(img, title, sub, box, sub_ink=main, big=250)
    else:  # duotone
        grey = ImageOps.autocontrast(_fill(art, W, H).convert("L"))
        img = ImageOps.colorize(grey, black=dark, white=main, mid=tuple(int(c * 0.6) for c in second)).convert("RGBA")
        _title(img, title, sub, (90, 90, W - 90, H - 90), ink=(255, 255, 255), sub_ink=second, align=side, plate=(8, 8, 10), big=240)
    img.convert("RGB").save(out, quality=93)
    return out
