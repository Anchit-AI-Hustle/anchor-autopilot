"""YouTube Short renderer (1080x1920, 30 fps, H.264 + AAC) built from one ffmpeg graph.

Each visual family gets its own audio-reactive layer (spectrum bars, waveform,
spectrogram or vectorscope), its own colours and a tempo-locked cover pulse, so
consecutive drops never share one template.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter

from .config import FONTS, Family, env
from .util import media_summary, run

W, H, FPS = 1080, 1920, 30
# ffmpeg's own AAC encoder uses perceptual noise substitution and intensity stereo at low
# bitrates, and on dense stereo techno that can throw a single +4 dB spike (measured on Robot
# Love, 2026-09-23). Off, always: the cost is nothing at 192k.
AAC_CLEAN = ["-aac_pns", "0", "-aac_is", "0"]
COVER = 900
COVER_Y = 330
VIZ_W, VIZ_H, VIZ_Y = 1080, 250, 1525   # between the meta line (1450) and the progress bar (1812)
SCOPE = 1180


# ------------------------------------------------------------------ hologram
# Every visual is a hologram: the art projected in light from an emitter on a dark stage,
# scanlines through it, a colour fringe in the family accent, a glow, and a flicker that
# follows the track. Cyan is the light; the family accent is the fringe, so consecutive
# drops still differ.
HOLO = (111, 246, 255)
HOLO_HEX = "#6ff6ff"


def _rgb(hex_: str) -> tuple[int, int, int]:
    h = hex_.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def holo_art(cover, size: int, fringe: str = "#ff3bd4") -> Image.Image:
    """The art as projected light: luminance tinted cyan, faint where the art is dark,
    baked scanlines, feathered edges, an accent fringe offset to the left and a glow."""
    src = cover if isinstance(cover, Image.Image) else Image.open(cover)
    g = np.asarray(ImageEnhance.Contrast(src.convert("L").resize((size, size), Image.LANCZOS)).enhance(1.3),
                   dtype=np.float32) / 255
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    edge = np.minimum.reduce([xx, yy, size - 1 - xx, size - 1 - yy]) / (size * 0.06)
    feather = np.clip(edge, 0, 1)
    lines = np.where((np.arange(size) % 4) == 0, 0.45, 1.0)[:, None]

    def layer(color, strength):
        a = np.clip((0.22 + 0.78 * g) * feather * lines * strength, 0, 1)
        rgb = np.stack([np.full_like(g, c) for c in color], -1) * (0.35 + 0.65 * g[..., None])
        return Image.fromarray(np.dstack([rgb, a * 255]).clip(0, 255).astype(np.uint8), "RGBA")

    base, fr = layer(HOLO, 0.92), layer(_rgb(fringe), 0.45)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.alpha_composite(base.filter(ImageFilter.GaussianBlur(max(4, size // 60))))   # glow
    out.alpha_composite(fr, (-max(3, size // 150), 0))                               # fringe
    out.alpha_composite(base)
    return out


def holo_stage(w: int, h: int, emitter: tuple[int, int, int] | None = None,
               beam_top: tuple[int, int, int] | None = None) -> Image.Image:
    """The dark stage: a deep navy fall-off, a perspective grid on the floor, and (when
    given) an emitter disc at (x, y, width) casting a beam up to (x, y, width)."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.sqrt(((xx - w / 2) / w) ** 2 + ((yy - h * 0.45) / h) ** 2)
    base = np.clip(1.0 - 1.6 * d, 0, 1)[..., None] * np.array([10, 22, 38], np.float32)
    img = Image.fromarray(base.clip(0, 255).astype(np.uint8), "RGB").convert("RGBA")
    from PIL import ImageDraw
    grid = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    horizon = int(h * 0.72)
    for i in range(-12, 13):                                    # lines to the vanishing point
        gd.line([(w / 2 + i * w / 10, h), (w / 2, horizon)], fill=(*HOLO, 26), width=2)
    k = 1.0
    while True:                                                 # rungs closing in on the horizon
        y = horizon + (h - horizon) / k
        if y - horizon < 3:
            break
        gd.line([(0, y), (w, y)], fill=(*HOLO, 22), width=2)
        k *= 1.35
    fade = Image.linear_gradient("L").resize((w, h - horizon))
    mask = Image.new("L", (w, h), 0)
    mask.paste(fade, (0, horizon))
    img.alpha_composite(Image.composite(grid, Image.new("RGBA", (w, h), (0, 0, 0, 0)), mask))
    if emitter and beam_top:
        beam = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        bd = ImageDraw.Draw(beam)
        (ex, ey, ew), (tx, ty, tw) = emitter, beam_top
        steps = 40
        for j in range(steps):                                  # a soft trapezoid, brightest at the emitter
            f = j / steps
            y0, y1 = ey + (ty - ey) * f, ey + (ty - ey) * (f + 1 / steps)
            half0, half1 = ew / 2 + (tw - ew) / 2 * f, ew / 2 + (tw - ew) / 2 * (f + 1 / steps)
            bd.polygon([(ex - half0, y0), (ex + half0, y0), (tx + half1, y1), (tx - half1, y1)],
                       fill=(*HOLO, int(46 * (1 - f) + 8)))
        img.alpha_composite(beam.filter(ImageFilter.GaussianBlur(10)))
        disc = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        dd = ImageDraw.Draw(disc)
        dd.ellipse([ex - ew / 2, ey - ew * 0.06, ex + ew / 2, ey + ew * 0.06], fill=(*HOLO, 170))
        img.alpha_composite(disc.filter(ImageFilter.GaussianBlur(14)))
        dd2 = ImageDraw.Draw(disc := Image.new("RGBA", (w, h), (0, 0, 0, 0)))
        dd2.ellipse([ex - ew * 0.42, ey - ew * 0.035, ex + ew * 0.42, ey + ew * 0.035], fill=(235, 255, 255, 220))
        img.alpha_composite(disc.filter(ImageFilter.GaussianBlur(3)))
    return img


def scanlines(w: int, h: int, out: Path) -> Path:
    """A transparent sheet of dark scanlines, 8 px taller than the frame so it can roll."""
    a = np.zeros((h + 8, w, 4), np.uint8)
    a[::4, :, 3] = 60
    a[1::4, :, 3] = 20
    Image.fromarray(a, "RGBA").save(out)
    return out


FLICKER = "0.03*sin(t*41)*sin(t*9.7)"   # a hologram never holds perfectly still


def _ff(c: str) -> str:
    return "0x" + c.lstrip("#")


def _viz(fam: Family) -> tuple[str, int, int]:
    """Audio-reactive layer: (filter, width, height). Black is keyed out afterwards."""
    a, b = _ff(fam.accent), _ff(fam.accent2)
    if fam.viz == "bars":
        return (f"showfreqs=s={VIZ_W}x{VIZ_H}:mode=bar:ascale=log:fscale=log:win_size=2048:"
                f"averaging=2:colors={a}|{b}", VIZ_W, VIZ_H)
    if fam.viz == "line":
        return (f"showfreqs=s={VIZ_W}x{VIZ_H}:mode=line:ascale=log:fscale=log:win_size=2048:"
                f"averaging=3:colors={a}|{b}", VIZ_W, VIZ_H)
    if fam.viz == "wave":
        return f"showwaves=s={VIZ_W}x{VIZ_H}:mode=cline:rate={FPS}:scale=sqrt:draw=full:colors={a}", VIZ_W, VIZ_H
    # scope: a Lissajous halo drawn behind the cover
    r, g, bl = (int(fam.accent[i:i + 2], 16) for i in (1, 3, 5))
    return (f"avectorscope=s={SCOPE}x{SCOPE}:mode=lissajous_xy:draw=line:scale=sqrt:zoom=1.25:rate={FPS}:"
            f"rc={r}:gc={g}:bc={bl}:ac=255:rf=18:gf=18:bf=18:af=18", SCOPE, SCOPE)


def background(cover: Path, out: Path) -> None:
    """The Short's stage (computed once, not per frame): dark, a grid floor, and the art's
    own colour as a faint haze behind the hologram so each record's stage differs."""
    stage = holo_stage(W, H)
    haze = Image.open(cover).convert("RGB").resize((W, W), Image.LANCZOS).filter(ImageFilter.GaussianBlur(90))
    haze = ImageEnhance.Brightness(haze).enhance(0.28).convert("RGBA")
    haze.putalpha(110)
    stage.alpha_composite(haze, (0, COVER_Y + COVER // 2 - W // 2))
    stage.convert("RGB").save(out, quality=92)


PULSE_AMP = 30      # px the cover grows on each beat
PULSE_DECAY = 3.2   # decay per beat: visible for ~3 frames at 30 fps, gone before the next beat


def pulse_curve(t: float, bpm: float, beat_offset: float = 0.0) -> float:
    """0..1 cover pulse: 1 exactly on the beat, decaying to ~0 before the next one."""
    beat = 60.0 / float(bpm)
    return math.exp(-PULSE_DECAY * ((t - beat_offset) % beat) / beat)


def pulse_expr(bpm: float, beat_offset: float = 0.0) -> str:
    """The same curve as an ffmpeg expression (t + beat keeps the modulo positive)."""
    beat = 60.0 / float(bpm)
    return (f"{COVER}+{PULSE_AMP}*exp(-{PULSE_DECAY}*"
            f"mod(t+{beat:.5f}-{beat_offset:.4f},{beat:.5f})/{beat:.5f})")


def build_graph(fam: Family, bpm: int, duration: float, texts: dict[str, Path],
                beat_offset: float = 0.0) -> str:
    anton = FONTS / "Anton.ttf"
    mono = FONTS / "JetBrainsMono-Bold.ttf"
    viz, vw, vh = _viz(fam)
    beat = 60.0 / bpm
    pulse = pulse_expr(bpm, beat_offset)
    title_y = COVER_Y + COVER + 50
    cover_mid = COVER_Y + COVER // 2
    if fam.viz == "scope":   # halo behind the cover
        layers = [f"[bg][viz]overlay=x={(W - vw) // 2}:y={cover_mid - vh // 2}:shortest=1[s0]",
                  f"[s0][cov]overlay=x='(W-w)/2':y='{COVER_Y}-(h-{COVER})/2':eval=frame[s2]"]
    else:                    # spectrum/wave band under the title
        layers = [f"[bg][cov]overlay=x='(W-w)/2':y='{COVER_Y}-(h-{COVER})/2':eval=frame[s1]",
                  f"[s1][viz]overlay=x={(W - vw) // 2}:y={VIZ_Y}:shortest=1[s2]"]
    return ";".join([
        "[0:v]format=yuv420p[bg]",
        # format must come BEFORE scale: a trailing format filter pins the link size and
        # freezes the per-frame resize, which is what killed the pulse
        f"[1:v]format=rgba,scale=w='{pulse}':h='{pulse}':eval=frame,setsar=1[cov]",
        "[2:a]asplit=2[aout][aviz]",
        f"[aviz]{viz},format=rgba,colorkey=0x000000:0.22:0.15[viz]",
        *layers,
        f"color=c={_ff(fam.accent)}:s=900x6:r={FPS}[barfill]",
        f"color=c=0x2a2a2a:s=900x6:r={FPS}[bartrack]",
        f"[bartrack][barfill]overlay=x='-900+900*t/{duration:.3f}':y=0:shortest=1[bar]",
        f"[s2]eq=brightness='{FLICKER}':eval=frame[s2f]",
        "[s2f][3:v]overlay=x=0:y='-mod(t*24,8)':shortest=1[s2l]",
        "[s2l][bar]overlay=x=90:y=1812:shortest=1[s3]",
        "[s3]"
        f"drawtext=fontfile='{mono}':textfile='{texts['artist']}':fontsize=44:fontcolor=0xF2F2F2:"
        f"x=(w-text_w)/2:y=150,"
        f"drawtext=fontfile='{anton}':textfile='{texts['title']}':fontsize=118:fontcolor={_ff(fam.accent)}:"
        f"shadowcolor=0x000000@0.7:shadowx=4:shadowy=6:x=(w-text_w)/2:y={title_y},"
        f"drawtext=fontfile='{mono}':textfile='{texts['meta']}':fontsize=34:fontcolor=0xE6E6E6:"
        f"x=(w-text_w)/2:y={title_y + 170},"
        f"drawtext=fontfile='{mono}':textfile='{texts['footer']}':fontsize=28:fontcolor=0xBDBDBD:"
        f"x=(w-text_w)/2:y=1848,"
        "format=yuv420p[vout]",
    ])


def render_short(cover_1080: Path, audio: Path, out: Path, fam: Family, brief: dict,
                 artist: str, handle: str, workdir: Path, beat_offset: float = 0.0,
                 crf: int = 21, maxrate: str = "8M") -> dict:
    workdir.mkdir(parents=True, exist_ok=True)
    duration = media_summary(audio)["duration"]
    texts = {
        "artist": "  ".join(artist.upper()),
        "title": brief["title"].upper(),
        # No musical key on screen: it tells a listener nothing and eats the meta line.
        "meta": f"{brief['lane_name'].upper()}",
        "footer": f"{handle}  ·  NEW TRACK EVERY DAY",
    }
    paths = {}
    for key, value in texts.items():
        p = workdir / f"text_{key}.txt"
        p.write_text(value, encoding="utf-8")
        paths[key] = p
    graph = build_graph(fam, int(brief["bpm"]), duration, paths, beat_offset)
    bg = workdir / "background.jpg"
    background(cover_1080, bg)
    holo = workdir / "cover-hologram.png"
    holo_art(cover_1080, COVER, fam.accent2).save(holo)
    lines = scanlines(W, H, workdir / "scanlines.png")
    run(["ffmpeg", "-y", "-hide_banner", "-v", "error",
         "-loop", "1", "-framerate", str(FPS), "-i", bg,
         "-loop", "1", "-framerate", str(FPS), "-i", holo,
         "-i", audio,
         "-loop", "1", "-framerate", str(FPS), "-i", lines,
         "-filter_complex", graph, "-map", "[vout]", "-map", "[aout]",
         "-t", f"{duration:.3f}", "-r", str(FPS),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-maxrate", maxrate,
         "-bufsize", f"{2 * int(maxrate[:-1])}M", "-profile:v", "high",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", *AAC_CLEAN, "-ar", "48000",
         "-movflags", "+faststart", out], timeout=1800)
    info = media_summary(out)
    problems = []
    if (info.get("width"), info.get("height")) != (W, H):
        problems.append(f"size {info.get('width')}x{info.get('height')}")
    if abs(info["duration"] - duration) > 0.5:
        problems.append(f"duration {info['duration']:.2f}s vs audio {duration:.2f}s")
    if info.get("vcodec") != "h264" or info.get("acodec") != "aac":
        problems.append(f"codecs {info.get('vcodec')}/{info.get('acodec')}")
    if problems:
        raise RuntimeError("rendered Short failed checks: " + "; ".join(problems))
    return info


def poster_frame(video: Path, out: Path, at: float = 3.0) -> None:
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{at:.2f}", "-i", video, "-frames:v", "1", "-q:v", "3", out],
        quiet=True)


# ------------------------------------------------------------- full-length videos
# The full track is a still frame over the audio, encoded at 2 fps: a 3-minute video comes
# out at 4-5 MB and renders in seconds, and because every frame is the same, YouTube's own
# thumbnail IS the composed frame - so the frame is designed as a thumbnail first.
#
# The 16:9 frame fills itself: the art bleeds edge to edge with the title and genre phrase set
# over it. The catalogue's earlier full-length frames put a small square cover in the middle
# of a blurred field; vidIQ scored one at 27/100, and "too much empty space" alone cost 40
# points of that. Nothing here leaves the frame empty.

def frame_169(cover: Path, brief: dict, lane_phrase: str, artist: str, out: Path,
              fringe: str = "#ff3bd4") -> Path:
    """The 16:9 frame and the thumbnail: the art as a hologram on the right, rising from its
    emitter, the title and genre line glowing on the left. Set for a phone: YouTube shows it
    at about 170 px tall, so the title is big and nothing smaller than 80 px goes on it."""
    from PIL import ImageDraw, ImageFont
    # the design changes from post to post (anchor/thumbstyles.py, 2026-11-29: every thumbnail was
    # this one hologram design and the channel page looked like one picture repeated)
    if brief.get("thumb_style") != "hologram":
        from . import thumbstyles
        return thumbstyles.render(cover, brief["title"], lane_phrase, out, thumbstyles.style_for(brief), flip=mirror_layout(brief))
    W2, H2 = 1920, 1080
    art_size, ax, ay = 760, 1080, 90
    ex, ey = ax + art_size // 2, 1000
    stage = holo_stage(W2, H2, emitter=(ex, ey, 520), beam_top=(ex, ay + art_size - 40, art_size))
    # the song's own art fills the stage behind the hologram, so no two thumbnails share a
    # background (2026-11-21: one dark navy stage under every song made thumbnails 35/256 apart)
    stage = Image.alpha_composite(art_backdrop(cover, W2, H2), stage_veil(stage, 45))
    # the projection stands in a dark pool, so it reads as cyan light whatever the art's colour
    pool = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
    ImageDraw.Draw(pool).rectangle([ax - 30, ay - 30, ax + art_size + 30, ay + art_size + 30], fill=(4, 8, 14, 200))
    stage = Image.alpha_composite(stage, pool.filter(ImageFilter.GaussianBlur(40)))
    stage.alpha_composite(holo_art(cover, art_size, fringe), (ax, ay))

    def font(size):
        return ImageFont.truetype(str(FONTS / "Anton.ttf"), size)

    probe = ImageDraw.Draw(stage)
    room = 900
    title = brief["title"].upper()
    words = title.split()
    lines, size = [title], 260
    while probe.textlength(lines[0], font=font(size)) > room and size > 190:
        size -= 10
    if probe.textlength(title, font=font(size)) > room and len(words) > 1:
        best = min(range(1, len(words)), key=lambda k: abs(len(" ".join(words[:k])) - len(" ".join(words[k:]))))
        lines, size = [" ".join(words[:best]), " ".join(words[best:])], 220
        while max(probe.textlength(l, font=font(size)) for l in lines) > room and size > 130:
            size -= 10
    f = font(size)
    line_h = int(size * 0.98)
    subs = [lane_phrase.upper()]
    fs = font(max(84, int(size * 0.36)))
    while probe.textlength(subs[0], font=fs) > room and fs.size > 84:
        fs = font(fs.size - 6)
    while max(probe.textlength(t, font=fs) for t in subs) > room and fs.size > 60:
        fs = font(fs.size - 4)
    block = len(lines) * line_h + 40 + len(subs) * int(fs.size * 1.1)
    top = (H2 - block) // 2 - 20
    glow = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
    ink = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
    gd, idr = ImageDraw.Draw(glow), ImageDraw.Draw(ink)
    for i, line in enumerate(lines):
        yy = top + i * line_h
        gd.text((96, yy), line, font=f, fill=(*HOLO, 255))
        idr.text((96, yy), line, font=f, fill=(240, 254, 255, 255))
    yy = top + len(lines) * line_h + 40
    for j, t in enumerate(subs):
        gd.text((96, yy + j * int(fs.size * 1.1)), t, font=fs, fill=(*_rgb(fringe), 255))
        idr.text((96, yy + j * int(fs.size * 1.1)), t, font=fs, fill=(*_rgb(fringe), 255))
    if mirror_layout(brief):
        # half the songs stand the hologram on the left and set the title on the right
        stage = stage.transpose(Image.FLIP_LEFT_RIGHT)
        glow = glow.transpose(Image.FLIP_LEFT_RIGHT)
        ink = ink.transpose(Image.FLIP_LEFT_RIGHT)
        shift = W2 - 96 - max(probe.textlength(t, font=f) for t in lines)
        glow, ink = (Image.new("RGBA", (W2, H2), (0, 0, 0, 0)), Image.new("RGBA", (W2, H2), (0, 0, 0, 0)))
        gd, idr = ImageDraw.Draw(glow), ImageDraw.Draw(ink)
        for i, line in enumerate(lines):
            x = W2 - 96 - probe.textlength(line, font=f)
            gd.text((x, top + i * line_h), line, font=f, fill=(*HOLO, 255))
            idr.text((x, top + i * line_h), line, font=f, fill=(240, 254, 255, 255))
        yy = top + len(lines) * line_h + 40
        for j, t in enumerate(subs):
            x = W2 - 96 - probe.textlength(t, font=fs)
            gd.text((x, yy + j * int(fs.size * 1.1)), t, font=fs, fill=(*_rgb(fringe), 255))
            idr.text((x, yy + j * int(fs.size * 1.1)), t, font=fs, fill=(*_rgb(fringe), 255))
    stage.alpha_composite(glow.filter(ImageFilter.GaussianBlur(16)))
    stage.alpha_composite(ink)
    stage.convert("RGB").save(out, quality=93)
    return out


def mirror_layout(brief: dict) -> bool:
    """Which side the title sits on, from the song (its seed, else its title), never the same
    pattern day after day."""
    import zlib
    key = str(brief.get("art_seed") or brief.get("seed") or brief.get("title") or "")
    return zlib.crc32(key.encode()) % 2 == 1


def art_backdrop(cover: Path, w: int, h: int) -> Image.Image:
    """The cover, cropped to fill the frame, blurred a little and dimmed: the song's picture as
    the room the hologram stands in. The title side stays darker so it reads on a phone."""
    art = Image.open(cover).convert("RGB")
    s = max(w / art.width, h / art.height)
    art = art.resize((int(art.width * s) + 1, int(art.height * s) + 1), Image.LANCZOS)
    art = art.crop(((art.width - w) // 2, (art.height - h) // 2, (art.width - w) // 2 + w, (art.height - h) // 2 + h))
    art = art.filter(ImageFilter.GaussianBlur(6))
    ramp = np.clip(np.linspace(0.3, 0.65, w, dtype=np.float32), 0, 1)[None, :, None]
    arr = np.asarray(art, dtype=np.float32) * ramp
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB").convert("RGBA")


def stage_veil(stage: Image.Image, alpha: int = 110) -> Image.Image:
    """The dark stage laid over the backdrop at partial strength: grid, emitter and beam stay."""
    a = np.asarray(stage.convert("RGBA")).copy()
    # the stage's light (emitter, beam, grid lines) stays whole; its dark lets the art through
    luma = a[..., :3].astype(np.float32).max(axis=2)
    a[..., 3] = np.clip(alpha + (luma - 25) * 4, alpha, 255).astype(np.uint8)
    return Image.fromarray(a, "RGBA")


def frame_916(cover: Path, out: Path, fringe: str = "#ff3bd4") -> Path:
    """The 9:16 full-track frame: the hologram over its emitter, centred for a phone."""
    W2, H2 = 1080, 1920
    size, ay = 940, 330
    ex, ey = W2 // 2, 1640
    stage = holo_stage(W2, H2, emitter=(ex, ey, 620), beam_top=(ex, ay + size - 40, size))
    stage.alpha_composite(holo_art(cover, size, fringe), ((W2 - size) // 2, ay))
    stage.convert("RGB").save(out, quality=93)
    return out


def render_still(frame: Path, audio: Path, out: Path, crf: int = 23) -> dict:
    duration = media_summary(audio)["duration"]
    run(["ffmpeg", "-y", "-hide_banner", "-v", "error", "-loop", "1", "-framerate", "2", "-i", frame,
         "-i", audio, "-c:v", "libx264", "-preset", "ultrafast", "-tune", "stillimage", "-crf", str(crf),
         "-r", "2", "-g", "60", "-pix_fmt", "yuv420p", "-shortest",
         "-c:a", "aac", "-b:a", "192k", *AAC_CLEAN, "-ar", "48000", "-movflags", "+faststart", out], timeout=900)
    info = media_summary(out)
    if abs(info["duration"] - duration) > 1.5:
        raise RuntimeError(f"full render truncated: {info['duration']:.1f}s vs audio {duration:.1f}s")
    return info


def beat_pulse_expr(bpm: float, beat_offset: float = 0.0, amp: float = 1.0, t0: float = 0.0) -> str:
    """0..amp pulse as an ffmpeg expression: amp exactly on the beat, gone before the next.
    ``t0`` is the absolute time of the stream's frame 0 (a scene that starts mid-song)."""
    beat = 60.0 / float(bpm)
    return (f"{amp}*exp(-{PULSE_DECAY}*mod(t+{t0:.5f}+{beat:.5f}-{beat_offset:.4f},{beat:.5f})/{beat:.5f})")


def beat_step_expr(bpm: float, beat_offset: float = 0.0, t0: float = 0.0) -> str:
    """Beats elapsed as an ffmpeg expression, eased so each one is a surge that starts on the kick
    and settles before the next: movement driven by it (a turn, a scroll) moves on the beat, not
    at a constant speed beside it. ``t0`` is the absolute time of the stream's frame 0."""
    b = f"((t+{t0:.5f}-{beat_offset:.4f})/{60.0 / float(bpm):.5f})"
    return f"(floor({b})+1-pow(1-({b}-floor({b})),4))"


def render_motion(frame: Path, audio: Path, out: Path, accent: str, crf: int = 23, timeout: int = 1800,
                  bpm: float | None = None, beat_offset: float = 0.0) -> dict:
    """The 16:9 frame as a motion-graphics video: the whole frame punches in on every beat (a
    2.4 % zoom that settles before the next one) with a matching brightness flash, a live
    spectrum in the family accent under the title, rolling scanlines, a flicker and a progress
    bar. A still frame lost most viewers inside thirty seconds (channel analytics, Sept 2026:
    0:30 average view from impressions); something that moves with the kick keeps them. Without
    ``bpm`` (hand-made records of unknown tempo) the beat layers are left out and the spectrum,
    scanlines and bar remain."""
    duration = media_summary(audio)["duration"]
    lines = scanlines(1920, 1080, Path(out).with_suffix(".scanlines.png"))
    a = _ff(accent)
    if bpm:
        punch = beat_pulse_expr(bpm, beat_offset)
        # format before scale: a trailing format pins the link size and freezes the per-frame resize
        bg = (f"[0:v]format=yuv420p,scale=w='1920*(1+0.024*({punch}))':h=-2:eval=frame,crop=1920:1080,"
              f"eq=brightness='{FLICKER}+0.055*({punch})':eval=frame[bg]")
    else:
        bg = f"[0:v]format=yuv420p,eq=brightness='{FLICKER}':eval=frame[bg]"
    graph = ";".join([
        bg,
        "[1:a]asplit=2[aout][aviz]",
        f"[aviz]showfreqs=s=960x190:mode=bar:ascale=log:fscale=log:win_size=2048:averaging=2:colors={a}|{a},"
        "format=rgba,colorkey=0x000000:0.25:0.15,colorchannelmixer=aa=0.8[wave]",
        "[bg][wave]overlay=x=80:y=860:shortest=1[s1]",    # under the title; the hologram keeps its own side
        "[s1][2:v]overlay=x=0:y='-mod(t*24,8)':shortest=1[s1l]",
        f"color=c={a}:s=1920x8:r=30[fill]",
        "color=c=0x0a1622:s=1920x8:r=30[track]",
        f"[track][fill]overlay=x='-1920+1920*t/{duration:.3f}':y=0:shortest=1[bar]",
        "[s1l][bar]overlay=x=0:y=1072:shortest=1,format=yuv420p[vout]",
    ])
    run(["ffmpeg", "-y", "-hide_banner", "-v", "error", "-loop", "1", "-framerate", "30", "-i", frame,
         "-i", audio, "-loop", "1", "-framerate", "30", "-i", lines,
         "-filter_complex", graph, "-map", "[vout]", "-map", "[aout]",
         "-t", f"{duration:.3f}", "-r", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
         "-maxrate", "3500k", "-bufsize", "7M", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", *AAC_CLEAN, "-ar", "48000", "-movflags", "+faststart", out], timeout=timeout)
    lines.unlink(missing_ok=True)
    info = media_summary(out)
    if abs(info["duration"] - duration) > 1.5:
        raise RuntimeError(f"full render truncated: {info['duration']:.1f}s vs audio {duration:.1f}s")
    return info


def master_beat_offset(audio: Path, bpm: float) -> float:
    """The beat grid's phase in a whole master, so the pulses land on the kick."""
    from .audio import beat_phase, decode
    return beat_phase(decode(audio).mean(axis=1), float(bpm))


def cinematic_shots(brief: dict) -> list:
    """The cinematic shots this drop's video uses, or [] for the scene video. The look chosen on
    the Sync with Suno page decides: "motion" keeps the lyrical + motion + 3D scene video."""
    from . import cinematic
    if (brief.get("video_style") or "auto") == "motion":
        return []
    song_id = brief.get("cinematic_id") or brief.get("theme")
    try:
        shots = cinematic.shots_for(song_id, sync=True)
        if shots or env("ANCHOR_STORY_STILLS", "1") == "0":
            return shots
        # no filmed shots: the storyboard made into shots from stills, when an image provider is
        # set up (2026-11-28: every video had been the motion-graphics fallback)
        from . import storystills
        return storystills.ensure(song_id, budget_s=float(env("ANCHOR_STILLS_BUDGET_S", "900")))
    except Exception as exc:  # noqa: BLE001 - the scene video still makes the drop
        print(f"::warning::story shots failed, using the scene video: {exc}"[:600])
        return []


def render_full(art_raw: Path, cover: Path, audio: Path, out_dir: Path, base: str, brief: dict,
                lane_phrase: str, artist: str, accent: str | None = None, *, fam: Family | None = None,
                cover_1080: Path | None = None, handle: str | None = None,
                beat_offset: float | None = None, lines: list[dict] | None = None) -> dict:
    """The 16:9 YouTube video and the 9:16 Reel, both verified against the audio length.

    ``art_raw`` is the artwork before the cover typography: the 16:9 frame sets its own title
    so nothing half-cropped shows through. ``cover`` is the finished square for the Reel.
    Both move with the record: the 16:9 punches in on every beat with a live spectrum, and the
    9:16 is the Short's design (beat-pulsed hologram cover, spectrum, title) for the whole
    track. Without ``fam`` / ``cover_1080`` the 9:16 falls back to a still at 2 fps; without
    ``accent`` the 16:9 does. Both are scene videos (``scenes.py``) when ``accent`` and a tempo are known, with the timed
    ``lines`` as a caption.
    """
    fringe = accent or "#ff3bd4"
    f169 = frame_169(art_raw if art_raw.exists() else cover, brief, lane_phrase, artist, out_dir / "frame-169.jpg", fringe)
    f916 = frame_916(cover, out_dir / "frame-916.jpg", fringe)
    v169 = out_dir / f"{base}-full-169.mp4"
    v916 = out_dir / f"{base}-full-916.mp4"
    bpm = brief.get("bpm")
    if bpm and beat_offset is None:
        beat_offset = master_beat_offset(audio, float(bpm))
    if accent and bpm:
        # the scene video: sections found in the audio, each with its own look, cut on the bar line
        from . import scenes
        from .ledger import clean_title
        work = out_dir / "scene-work"
        work.mkdir(parents=True, exist_ok=True)
        tex = scenes.square(art_raw if art_raw.exists() else cover, work / "tex.jpg")
        secs = scenes.song_sections(audio, float(bpm), beat_offset or 0.0)
        title, sub = clean_title(brief["title"]), f"{lane_phrase}"
        # real filmed-looking shots of the song's story when the Mac has made them (cinematic.py)
        from . import cinematic
        shots = cinematic_shots(brief)
        sung = brief.get("lyrics_sung") or brief.get("lyrics") or ""
        if shots:
            try:
                i169 = cinematic.render_cinematic_video(shots, audio, v169, accent, secs, title, sub, work / "ch",
                                                        bpm=float(bpm), beat_offset=beat_offset or 0.0, lines=lines,
                                                        lyrics=sung)
                i916 = cinematic.render_cinematic_video(shots, audio, v916, accent, secs, title, sub, work / "cv",
                                                        bpm=float(bpm), beat_offset=beat_offset or 0.0, lines=lines,
                                                        vertical=True, crf=24, lyrics=sung)
                return {"full_169": {"file": v169.name, **i169}, "full_916": {"file": v916.name, **i916},
                        "thumbnail": f169.name, "scenes": len(secs), "lyrics": len(lines or []),
                        "cinematic": len(shots)}
            except Exception as exc:  # noqa: BLE001 - the scene video below still makes the drop
                print(f"::warning::cinematic video failed, using the scene video: {exc}"[:900])
        i169 = scenes.render_scene_video(tex, audio, v169, accent, secs, title, sub, work / "h", world=brief.get("visual_world"), bpm=float(bpm),
                                         beat_offset=beat_offset or 0.0, lines=lines)
        i916 = scenes.render_scene_video(tex, audio, v916, accent, secs, title, sub, work / "v", world=brief.get("visual_world"), bpm=float(bpm),
                                         beat_offset=beat_offset or 0.0, lines=lines, vertical=True, crf=24)
        return {"full_169": {"file": v169.name, **i169}, "full_916": {"file": v916.name, **i916},
                "thumbnail": f169.name, "scenes": len(secs), "lyrics": len(lines or [])}
    i169 = (render_motion(f169, audio, v169, accent, crf=23, bpm=bpm, beat_offset=beat_offset or 0.0)
            if accent else render_still(f169, audio, v169, crf=23))
    if fam is not None and cover_1080 is not None and Path(cover_1080).exists() and bpm:
        # a whole track at the Short's 8 Mbit/s is 140 MB; the Reel is hosted on Pages and fetched by Instagram
        i916 = render_short(cover_1080, audio, v916, fam, brief, artist, handle or "", out_dir / "video-work-full",
                            beat_offset=beat_offset or 0.0, crf=24, maxrate="4M")
    else:
        i916 = render_still(f916, audio, v916, crf=24)
    return {"full_169": {"file": v169.name, **i169}, "full_916": {"file": v916.name, **i916},
            "thumbnail": f169.name}
