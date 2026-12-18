"""One motion-graphics video per song, built from scenes that follow the music.

``render_scene_video`` takes the song's sections (``structure.sections``: intro, build, groove,
drop, breakdown, outro, every cut on a bar line) and gives each its own look, all driven by the
same beat grid so the picture hits on the kick:

* card: the artwork as a card pulsing over its own blurred glow (intros, outros)
* mirror: the artwork rotating in a four-way mirror (builds speed up and strobe, some drops)
* corridor: a 3D fly-through, floor and ceiling of artwork scrolling to the horizon (drops, grooves)
* glitch: zoom punch with the colour channels splitting on every beat (drops, grooves)
* spectrum: a slow blurred glow, a turning disc and a big spectrum (breakdowns)

Every scene starts with a white flash on the bar line and carries a section tag; the song title
opens the video. Where timed lyrics exist they run as a caption over every scene. It is one
ffmpeg graph and one encode: scenes are trimmed to whole frames and joined, so cuts and beat
pulses cannot drift against the audio however many scenes there are.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from . import fx, lyrics as lyr, viz
from .audio import decode
from .util import log
from .video import AAC_CLEAN, _ff, beat_pulse_expr, beat_step_expr, media_summary, scanlines

FPS = 30
LINGER = 1.2              # seconds a sung line stays up after its last word
# which looks each kind of section may take, in order of preference
LOOKS = {
    "intro": ["card", "glitch"],
    "outro": ["card", "glitch"],
    "build": ["mirror", "glitch"],
    "groove": ["glitch", "corridor", "mirror"],
    "drop": ["corridor", "glitch", "mirror"],
    "breakdown": ["spectrum"],
}


# Visual worlds (Anchit, 2026-11-11: "ensure unique different types of visuals in videos - all
# have the same style"). Every video used the five hologram looks above under the same scanlines.
# Now each song gets one world: its own looks for each kind of section, its own colour grade and
# its own finish over the picture, and no world comes back within WORLD_GAP songs.
WORLDS = {
    "hologram": {"looks": LOOKS, "grade": "", "finish": "scan"},
    "kaleidoscope": {"looks": {"intro": ["card"], "outro": ["card", "kaleido"], "build": ["kaleido", "mirror"],
                               "groove": ["kaleido", "tunnel"], "drop": ["tunnel", "kaleido", "mirror"],
                               "breakdown": ["spectrum"]},
                     "grade": "eq=saturation=1.35", "finish": "none"},
    "neon wire": {"looks": {"intro": ["neon"], "outro": ["neon"], "build": ["neon", "mosaic"],
                            "groove": ["neon", "tunnel"], "drop": ["neon", "tunnel", "mosaic"], "breakdown": ["neon"]},
                  "grade": "eq=contrast=1.1", "finish": "scan"},
    "vhs tape": {"looks": {"intro": ["vhs"], "outro": ["vhs"], "build": ["vhs", "mosaic"],
                           "groove": ["vhs", "glitch"], "drop": ["vhs", "glitch", "mosaic"], "breakdown": ["card"]},
                 "grade": "curves=preset=vintage", "finish": "grain"},
    "warehouse": {"looks": {"intro": ["card"], "outro": ["card"], "build": ["mirror", "grid"],
                            "groove": ["corridor", "grid"], "drop": ["grid", "corridor", "tunnel"], "breakdown": ["spectrum"]},
                  "grade": "eq=contrast=1.3:saturation=0.55", "finish": "grain"},
    "pop art": {"looks": {"intro": ["duotone"], "outro": ["duotone"], "build": ["grid", "duotone"],
                          "groove": ["duotone", "grid", "kaleido"], "drop": ["grid", "duotone", "kaleido"],
                          "breakdown": ["duotone"]},
                "grade": "", "finish": "none"},
    "acid strobe": {"looks": {"intro": ["glitch"], "outro": ["card", "glitch"], "build": ["mirror", "glitch"],
                              "groove": ["glitch", "tunnel", "mosaic"], "drop": ["glitch", "tunnel", "mosaic"],
                              "breakdown": ["spectrum"]},
                    "grade": "eq=contrast=1.35:saturation=1.45", "finish": "scan"},
    "euro rave": {"looks": {"intro": ["card", "duotone"], "outro": ["card", "kaleido"], "build": ["mirror", "kaleido"],
                            "groove": ["duotone", "kaleido", "tunnel"], "drop": ["kaleido", "corridor", "duotone"],
                            "breakdown": ["spectrum"]},
                  "grade": "eq=contrast=1.22:saturation=1.5", "finish": "none"},
}
WORLD_GAP = 3


def pick_world(seed: int, recent: list[str] | tuple[str, ...] = (), slot: int | None = None) -> str:
    """The song's visual world, among the worlds the last WORLD_GAP songs did not use. With the
    day's ``slot`` (1, 2, 3 ...) the day's songs take neighbouring worlds of that list, so no two
    songs of one day share a world even when two runs make them side by side (2026-11-13: two
    neon wire and two kaleidoscope songs went out the same evening); ``seed`` then picks the day."""
    names = sorted(WORLDS)
    fresh = [n for n in names if n not in set(list(recent)[-WORLD_GAP:])] or names
    start = int(seed) % len(names)
    # Rotate the eligible pool once per seed; slots index that same rotation so three songs
    # created together cannot collide even when recent worlds were excluded.
    ordered = [names[(start + step) % len(names)] for step in range(len(names)) if names[(start + step) % len(names)] in fresh]
    return ordered[(int(slot) - 1) % len(ordered)] if slot is not None else ordered[0]


def world_for(title: str) -> str:
    """A stable world for a video made outside the daily run (re-cuts, older songs): from its title."""
    import zlib
    return sorted(WORLDS)[zlib.crc32(title.encode()) % len(WORLDS)]


def assign_looks(secs: list[dict], world: str = "hologram") -> list[str]:
    """A look for every scene: the least-used one its kind allows that differs from the scene before,
    so neighbouring scenes never repeat and a long drop cycles through everything it can."""
    looks = (WORLDS.get(world) or WORLDS["hologram"])["looks"]
    used: dict[str, int] = {}
    out: list[str] = []
    for sc in secs:
        cands = looks.get(sc["kind"]) or ["glitch"]
        order = sorted(range(len(cands)), key=lambda j: (used.get(cands[j], 0), j))
        pick = next((cands[j] for j in order if not out or cands[j] != out[-1]), cands[order[0]])
        out.append(pick)
        used[pick] = used.get(pick, 0) + 1
    return out


def square(src: Path, dst: Path, size: int = 1080) -> Path:
    """The artwork as a square texture for the scenes: centre crop, resized."""
    from PIL import Image
    im = Image.open(src).convert("RGB")
    side = min(im.size)
    left, top = (im.width - side) // 2, (im.height - side) // 2
    im.crop((left, top, left + side, top + side)).resize((size, size), Image.LANCZOS).save(dst, quality=93)
    return dst


def song_sections(audio: Path, bpm: float, offset: float) -> list[dict]:
    from . import structure
    return structure.sections(decode(audio), bpm, offset)


def frames(sections: list[dict], duration: float) -> list[tuple[int, int]]:
    """(first, last+1) frame of every scene, contiguous and covering the whole song."""
    total = round(duration * FPS)
    cuts = [round(s["start"] * FPS) for s in sections] + [total]
    cuts[0] = 0
    out = []
    for a, b in zip(cuts, cuts[1:]):
        out.append((a, max(b, a + 1)))
    out[-1] = (out[-1][0], total)
    return out


def _scene(look: str, i: int, W: int, H: int, sc: dict, n0: int, n1: int, bpm: float, off: float,
           first: bool, rgb: tuple[int, int, int] = (255, 59, 212)) -> list[str]:
    """Filter lines from the trimmed artwork ``[t{i}]`` to ``[o{i}]`` for one scene."""
    t0 = n0 / FPS
    dur = (n1 - n0) / FPS
    P = beat_pulse_expr(bpm, off, 1.0, t0)
    Q = max(W, H)
    var = i
    beat = 60.0 / bpm
    S = beat_step_expr(bpm, off, t0)          # beats so far, each one a surge that lands on the kick
    hue = ((var * 37) % 24) - 12             # a small swing: the scenes stay in the cover's own colours
    sign = 1 if var % 2 == 0 else -1
    s = f"[t{i}]"
    L: list[str] = []
    if look == "card":
        C = int((min(W, H * 0.9)) * (0.62 if W > H else 0.8))
        L += [f"{s}split=2[ba{i}][ca{i}]",
              f"[ba{i}]scale={Q}:{Q},crop={W}:{H},gblur=sigma=40,"
              f"eq=brightness='-0.2+0.12*({P})':saturation=1.3:eval=frame[bg{i}]",
              f"[ca{i}]scale=w='{C}*(1+0.09*({P}))':h=-2:eval=frame[cd{i}]",
              f"[bg{i}][cd{i}]overlay=x='({W}-w)/2':y='({H}-h)/2-{int(H * 0.07)}':format=auto:shortest=1[x{i}]"]
    elif look == "mirror":
        build = sc["kind"] == "build"
        ang = (f"{sign}*({0.28 * beat:.5f}*({S})+0.06*({P}))" if not build
               else f"{sign}*(t*0.3+2.2*t*t/{dur:.3f}+0.2*({P}))")
        strobe = (f",eq=brightness='0.28*gt(mod(t/{beat:.5f}*(1+3*t/{dur:.3f}),1),0.82)':eval=frame" if build else "")
        L += [f"{s}scale=1620:1620,rotate=a='{ang}':ow=1620:oh=1620:c=black,crop=1080:1080,"
              f"scale={W // 2}:{H // 2}:force_original_aspect_ratio=increase,crop={W // 2}:{H // 2},split=2[qa{i}][qb{i}]",
              f"[qb{i}]hflip[qc{i}]", f"[qa{i}][qc{i}]hstack[tp{i}]",
              f"[tp{i}]split=2[ta{i}][tb{i}]", f"[tb{i}]vflip[bt{i}]",
              f"[ta{i}][bt{i}]vstack,scale=w='{W}*(1+0.08*({P}))':h=-2:eval=frame,crop={W}:{H},"
              f"hue=h='{hue}+10*sin((t+{t0:.3f})*0.9)':s=1.3,eq=brightness='0.10*({P})':eval=frame{strobe}[x{i}]"]
    elif look == "corridor":
        spd = 420 * (1 if var % 4 != 3 else -1)
        L += [f"{s}scale=1080:1080,split=4[ca{i}][cb{i}][cc{i}][cd{i}]",
              f"[cb{i}]vflip[cf{i}]",
              f"[ca{i}][cf{i}][cc{i}]vstack=inputs=3[st{i}]",
              f"[st{i}]crop=1080:1080:0:'mod({spd * beat:.3f}*({S})+1080*10,2160)',scale={W}:{H},"
              f"perspective=x0={W * 0.43:.0f}:y0={H * 0.5:.0f}:x1={W * 0.57:.0f}:y1={H * 0.5:.0f}:"
              f"x2=-{W * 1.0:.0f}:y2={H}:x3={W * 2.0:.0f}:y3={H}:sense=destination:eval=init,format=gbrp,split=2[fa{i}][fb{i}]",
              f"[fb{i}]vflip[fc{i}]", f"[fa{i}][fc{i}]blend=all_mode=lighten[fl{i}]",
              f"[cd{i}]scale={Q}:{Q},crop={W}:{H},gblur=sigma=30,eq=brightness=-0.35,format=gbrp[sk{i}]",
              f"[sk{i}][fl{i}]blend=all_mode=lighten,format=yuv420p,"
              f"eq=brightness='0.16*({P})':contrast=1.12:saturation=1.25:eval=frame,hue=h={hue}[x{i}]"]
    elif look == "glitch":
        L += [f"{s}scale=w='{Q}*(1.0+0.14*({P}))':h=-2:eval=frame,crop={W}:{H},"
              f"hue=h={hue}:s=1.05,split=3[ga{i}][gb{i}][gc{i}]",
              f"[ga{i}]colorchannelmixer=rr=1:gg=0:bb=0[gr{i}]",
              f"[gb{i}]colorchannelmixer=rr=0:gg=1:bb=0[gg{i}]",
              f"[gc{i}]colorchannelmixer=rr=0:gg=0:bb=1[gbl{i}]",
              f"color=c=black:s={W}x{H}:r={FPS}[k1{i}]", f"color=c=black:s={W}x{H}:r={FPS}[k2{i}]",
              f"color=c=black:s={W}x{H}:r={FPS}[k3{i}]",
              f"[k1{i}][gr{i}]overlay=x='{sign * 18}*({P})':y=0:shortest=1[r2{i}]",
              f"[k2{i}][gg{i}]overlay=x=0:y=0:shortest=1[g2{i}]",
              f"[k3{i}][gbl{i}]overlay=x='{-sign * 18}*({P})':y=0:shortest=1[b2{i}]",
              f"[r2{i}]format=gbrp[r3{i}]", f"[g2{i}]format=gbrp[g3{i}]", f"[b2{i}]format=gbrp[b3{i}]",
              f"[r3{i}][g3{i}]blend=all_mode=addition[rg{i}]",
              f"[rg{i}][b3{i}]blend=all_mode=addition,format=yuv420p,noise=alls=10:allf=t,"
              f"eq=brightness='0.08*({P})':eval=frame[x{i}]"]
    elif look == "kaleido":
        # an eight-way kaleidoscope: a turning quarter of the art folded on its diagonal, then mirrored
        L += [f"{s}scale=1620:1620,rotate=a='{sign}*({0.5 * beat:.5f}*({S})+0.1*({P}))':ow=1620:oh=1620:c=black,"
              f"crop=1080:1080,crop=540:540:0:0,split=2[ka{i}][kb{i}]",
              f"[kb{i}]transpose=1,hflip[kc{i}]", f"[ka{i}][kc{i}]blend=all_mode=lighten,"
              f"scale={W // 2}:{H // 2}:force_original_aspect_ratio=increase,crop={W // 2}:{H // 2},split=2[qa{i}][qb{i}]",
              f"[qb{i}]hflip[qc{i}]", f"[qa{i}][qc{i}]hstack[tp{i}]",
              f"[tp{i}]split=2[ta{i}][tb{i}]", f"[tb{i}]vflip[bt{i}]",
              f"[ta{i}][bt{i}]vstack,scale=w='{W}*(1+0.06*({P}))':h=-2:eval=frame,crop={W}:{H},"
              f"hue=h='{hue}+40*sin((t+{t0:.3f})*0.6)':s=1.5,eq=brightness='0.12*({P})':eval=frame[x{i}]"]
    elif look == "tunnel":
        # an endless zoom: the art falls toward the viewer every two beats with itself inside it
        z = f"(1+0.8*mod((t+{t0:.3f})/{2 * beat:.5f},1))"
        C = int(min(W, H) * 0.5)
        L += [f"{s}scale=1080:1080,split=2[ua{i}][ub{i}]",
              f"[ua{i}]scale=w='{Q}*{z}':h=-2:eval=frame,crop={W}:{H},eq=brightness=-0.3:saturation=1.3,hue=h={hue}[ug{i}]",
              f"[ub{i}]scale=w='{C}*{z}':h=-2:eval=frame[uf{i}]",
              f"[ug{i}][uf{i}]overlay=x='({W}-w)/2':y='({H}-h)/2':format=auto:shortest=1,"
              f"eq=brightness='0.12*({P})':eval=frame[x{i}]"]
    elif look == "mosaic":
        px = 20 + (var % 3) * 14
        L += [f"{s}scale=w='{Q}*(1+0.1*({P}))':h=-2:eval=frame,crop={W}:{H},"
              f"scale={max(8, W // px)}:{max(8, H // px)}:flags=area,scale={W}:{H}:flags=neighbor,"
              f"hue=h={hue}:s=1.4,eq=brightness='0.14*({P})':contrast=1.15:eval=frame[x{i}]"]
    elif look == "neon":
        L += [f"{s}scale=w='{Q}*(1+0.1*({P}))':h=-2:eval=frame,crop={W}:{H},"
              f"edgedetect=low=0.08:high=0.25:mode=colormix,"
              f"eq=saturation=2.2:contrast=1.4:brightness='0.05+0.12*({P})':eval=frame,split=2[na{i}][nb{i}]",
              f"[nb{i}]gblur=sigma=12[ng{i}]",
              f"[na{i}][ng{i}]blend=all_mode=screen,hue=h='{hue}+30*sin((t+{t0:.3f})*0.8)'[x{i}]"]
    elif look == "vhs":
        sh = 6 + var % 5
        L += [f"{s}scale={Q + 48}:{Q + 48},crop={W}:{H}:'24+10*sin((t+{t0:.3f})*37)':24,"
              f"rgbashift=rh={sh}:bh=-{sh}:edge=wrap,noise=alls=26:allf=t+u,"
              f"eq=saturation=0.8:contrast=1.15:brightness='0.1*({P})':eval=frame,hue=h={hue}[x{i}]"]
    elif look == "grid":
        M = max(W, H) // 3
        L += [f"{s}scale=w='{M}*(1+0.12*({P}))':h=-2:eval=frame,crop={W // 3}:{H // 3},split=3[g1{i}][g2{i}][g3{i}]",
              f"[g2{i}]hflip,negate[gn{i}]",
              f"[g1{i}][gn{i}][g3{i}]hstack=inputs=3,split=3[r1{i}][r2{i}][r3{i}]",
              f"[r2{i}]hflip[rf{i}]",
              f"[r1{i}][rf{i}][r3{i}]vstack=inputs=3,scale={W}:{H},hue=h={hue}:s=1.4,"
              f"eq=brightness='0.1*({P})':eval=frame[x{i}]"]
    elif look == "duotone":
        r, g_, b = rgb
        d = (12, 10, 34)
        L += [f"{s}scale=w='{Q}*(1+0.08*({P}))':h=-2:eval=frame,crop={W}:{H},hue=s=0,"
              f"eq=contrast=1.7:brightness='0.1*({P})':eval=frame,format=rgb24,"
              f"lutrgb=r='{d[0]}+val*{r - d[0]}/255':g='{d[1]}+val*{g_ - d[1]}/255':b='{d[2]}+val*{b - d[2]}/255',"
              f"format=yuv420p[x{i}]"]
    else:                                                     # spectrum (breakdown)
        C = int(min(W, H) * (0.5 if W > H else 0.62))
        L += [f"{s}split=2[ba{i}][ca{i}]",
              f"[ba{i}]scale=w='{Q}*(1.05+0.004*t)':h=-2:eval=frame,crop={W}:{H},gblur=sigma=28,"
              f"eq=brightness=-0.28:saturation=1.2,hue=h={hue}[bg{i}]",
              f"[ca{i}]scale={C}:{C},format=rgba,rotate=a='{0.35 * beat:.5f}*({S})*{sign}':ow={int(C * 1.42)}:oh={int(C * 1.42)}:"
              f"c=0x00000000[dk{i}]",
              f"[bg{i}][dk{i}]overlay=x='({W}-w)/2':y='({H}-h)/2-{int(H * 0.04)}':format=auto:shortest=1[x{i}]"]
    flash = "" if first else f",eq=brightness='0.7*exp(-14*t)':eval=frame"
    L[-1] = L[-1].rsplit("[x", 1)[0] + f"{flash}[y{i}]"
    count = n1 - n0
    L.append(f"[y{i}]setsar=1,format=yuv420p,fps={FPS},tpad=stop_mode=clone:stop=3,trim=end_frame={count},"
             f"setpts=PTS-STARTPTS[o{i}]")
    return L


def write_ass(path: Path, accent: str, W: int, H: int, secs: list[dict], lines: list[dict],
              title: str, sub: str, handle: str = "") -> Path:
    vert = H > W
    cap = 58 if vert else 54                     # the eyebrow line
    hero = 250 if vert else 230                  # the word being sung; long words shrink to fit
    left = int(W * (0.075 if vert else 0.065))
    eye_y, hero_y = (int(H * 0.38), int(H * 0.38) + 74) if vert else (int(H * 0.34), int(H * 0.34) + 66)
    head = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 0",
            "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
            "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,"
            "Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,"
            "MarginV,Encoding",
            # Stable full-line karaoke; no per-word motion over the background.
            f"Style: Cap,Anton,{cap},{lyr._bgr(accent)},&H00FFFFFF,&H50000000,&H64000000,0,0,0,0,100,100,2,0,1,4,2,7,"
            f"0,0,0,1",
            f"Style: Hero,Anton,{hero},&H00FFFFFF,&H00FFFFFF,&H30000000,&H64000000,0,0,0,0,100,100,1,0,1,6,4,7,"
            f"0,0,0,1",
            f"Style: Halo,Anton,{hero},&HA0000000,&HA0000000,&HA0000000,&HFF000000,0,0,0,0,100,100,1,0,1,26,0,7,"
            f"0,0,0,1",
            f"Style: Title,Anton,{int(W * ((0.115 if not vert else 0.15) * 0.42))},&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,0,0,0,"
            "0,100,100,3,0,1,4,3,5,60,60,0,1",
            f"Style: Sub,Anton,{int(W * (0.03 if not vert else 0.05))},{lyr._bgr(accent)},{lyr._bgr(accent)},&H00000000,"
            "&H90000000,0,0,0,0,100,100,6,0,1,2,2,5,60,60,0,1",
            f"Style: Tag,Anton,{int(W * (0.022 if not vert else 0.04))},{lyr._bgr(accent)},{lyr._bgr(accent)},"
            "&H00000000,&H90000000,0,0,0,0,100,100,5,0,1,2,2,7,60,60,50,1",
            "", "[Events]", "Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text"]
    ev = []
    t0 = secs[0]["end"] if secs[0]["kind"] == "intro" else 6.0
    show = min(t0, 9.0)
    ty, sy = (0.72, 0.82) if not vert else (0.70, 0.78)
    ty, sy = (0.075, 0.125) if not vert else (0.085, 0.125)      # the title sits at the top, clear of the artwork and the caption
    ev.append(f"Dialogue: 3,{lyr._t(0.2)},{lyr._t(show)},Title,,0,0,0,,"
              f"{{\\pos({W // 2},{int(H * ty)})\\fad(500,500)}}{lyr._esc(title).upper()}")
    ev.append(f"Dialogue: 3,{lyr._t(0.5)},{lyr._t(show)},Sub,,0,0,0,,"
              f"{{\\pos({W // 2},{int(H * sy)})\\fad(500,500)}}{lyr._esc(sub).upper()}")
    seen: dict[str, int] = {}
    for sc in secs:
        k = sc["kind"]
        seen[k] = seen.get(k, 0) + 1
        label = {"intro": "INTRO", "outro": "OUTRO", "build": "BUILD", "drop": "DROP", "groove": "GROOVE",
                 "breakdown": "BREAKDOWN"}[k]
        n = f" {seen[k]:02d}" if k in ("drop", "build", "groove", "breakdown") else ""
        if k == "intro":
            continue
        ev.append(f"Dialogue: 3,{lyr._t(sc['start'] + 0.05)},{lyr._t(min(sc['end'], sc['start'] + 2.6))},Tag,,0,0,0,,"
                  f"{{\\fad(120,300)}}// {label}{n}")
    for i, ln in enumerate(lines):
        t0_ = max(0.0, ln["start"] - 0.2)
        last = max(e for _w, _s, e in ln["words"])
        # off the screen once it has been sung: through an instrumental stretch the frame stays clear
        t1_ = min((lines[i + 1]["start"] - 0.2) if i + 1 < len(lines) else 1e9, last + LINGER)
        if t1_ <= t0_:
            continue
        parts, cursor = [], t0_                 # karaoke time counts from the event start, not the first word
        for wd, s, e in ln["words"]:
            lead = max(0, round((s - cursor) * 100))
            if lead:
                parts.append(f"{{\\k{lead}}}")
            parts.append(f"{{\\kf{max(1, round((e - s) * 100))}}}{lyr._esc(wd).upper()} ")
            cursor = e
        ev.append(f"Dialogue: 4,{lyr._t(t0_)},{lyr._t(t1_)},Cap,,0,0,0,,"
                  f"{{\\an8\\pos({W // 2},{int(H * 0.78)})\\bord5}}{''.join(parts)}")
        # No per-word scale, position or opacity animation: only karaoke colour changes.
    path.write_text("\n".join(head + ev) + "\n", encoding="utf-8")
    return path


def hero_size(word: str, W: int, base: int) -> int:
    """The hero word's font size: ``base``, smaller for a long word so it never leaves the frame
    (Anton caps run about 0.5 em wide)."""
    room = W * 0.86
    return int(max(70, min(base, room / max(1, len(word)) / 0.5)))


def hero_words(ln: dict, line_end: float, x: int, y: int, W: int, base: int, accent: str, title: str) -> list[str]:
    """One event per sung word: it lands big the moment it is sung (a quick scale-down and
    unblur from 135 %) and holds until the next word, the last one until the line leaves.
    Words of the song's title land in the accent colour."""
    out = []
    words = ln["words"]
    title_words = {w.strip(".,!?'").lower() for w in (title or "").split()}
    for k, (wd, s, e) in enumerate(words):
        t0 = max(0.0, s - 0.03)
        t1 = words[k + 1][1] - 0.03 if k + 1 < len(words) else line_end
        if t1 - t0 < 0.08:
            continue
        size = hero_size(wd, W, base)
        txt = lyr._esc(wd).upper()
        colour = f"\\1c{lyr._bgr(accent)}" if wd.strip(".,!?'").lower() in title_words else ""
        pop = (f"\\fs{size}\\fscx135\\fscy135\\blur9\\alpha&HFF&"
               f"\\t(0,130,\\fscx100\\fscy100\\blur0\\alpha&H00&)\\fad(0,90)")
        halo = (f"\\fs{size}\\fscx135\\fscy135\\blur22\\1a&HFF&\\3a&HFF&"
                f"\\t(0,130,\\fscx100\\fscy100\\3a&H68&)\\fad(0,90)")
        out.append(f"Dialogue: 5,{lyr._t(t0)},{lyr._t(t1)},Halo,,0,0,0,,{{\\pos({x},{y}){halo}}}{txt}")
        out.append(f"Dialogue: 6,{lyr._t(t0)},{lyr._t(t1)},Hero,,0,0,0,,{{\\pos({x},{y}){pop}{colour}}}{txt}")
    return out


def _parts(fr: list[tuple[int, int]], k: int) -> list[list[int]]:
    """Scenes split into ``k`` runs of neighbours with about the same number of frames each."""
    total = fr[-1][1] or 1
    groups: list[list[int]] = [[]]
    for i, (n0, n1) in enumerate(fr):
        if groups[-1] and n0 >= total * len(groups) / k and len(groups) < k:
            groups.append([])
        groups[-1].append(i)
    return [g for g in groups if g]


def _render_part(job: dict) -> str:
    """One run of scenes as its own silent video, its frames and times exactly where they sit in
    the whole song (the bar, the scanlines and the lyrics are shifted by the part's start)."""
    W, H, idx, secs, fr, looks = job["W"], job["H"], job["idx"], job["secs"], job["fr"], job["looks"]
    N0, N1 = fr[idx[0]][0], fr[idx[-1]][1]
    T0 = N0 / FPS
    m = len(idx)
    g = [f"[0:v]format=yuv420p,split={m}" + "".join(f"[s{i}]" for i in idx)]
    for i in idx:
        n0, n1 = fr[i]
        g.append(f"[s{i}]trim=start_frame={n0}:end_frame={n1},setpts=PTS-STARTPTS[t{i}]")
        g += _scene(looks[i], i, W, H, secs[i], n0, n1, job["bpm"], job["off"], i == 0, job["rgb"])
    g.append("".join(f"[o{i}]" for i in idx) + f"concat=n={m}:v=1:a=0[body]")
    g += [f"[2:v]scale={W}:{H}:flags=bilinear,format=rgba[fxl]", "[body][fxl]overlay=x=0:y=0:format=auto:shortest=1[v2]"]
    w = WORLDS.get(job.get("world") or "hologram") or WORLDS["hologram"]
    if w["finish"] == "scan":
        g.append(f"[v2][1:v]overlay=x=0:y='-mod((t+{T0:.4f})*24,8)':shortest=1[v3]")
    elif w["finish"] == "grain":
        g.append("[v2]noise=alls=12:allf=t[v3]")
    else:
        g.append("[v2]null[v3]")
    grade = f",{w['grade']}" if w["grade"] else ""
    g.append(f"color=c={job['accent']}:s={W}x8:r={FPS}[fill]")
    g.append(f"color=c=0x0a1622:s={W}x8:r={FPS}[track]")
    g.append(f"[track][fill]overlay=x='-{W}+{W}*(t+{T0:.4f})/{job['duration']:.3f}':y=0:shortest=1[bar]")
    g.append(f"[v3][bar]overlay=x=0:y={H - 8}:shortest=1,vignette=PI/5{grade},setpts=PTS+{T0:.4f}/TB,"
             f"subtitles=scenes.ass:fontsdir={_fonts()},setpts=PTS-STARTPTS,format=yuv420p[vout]")
    out = Path(job["work"]) / f"part-{idx[0]:03d}.mp4"
    cmd = ["ffmpeg", "-y", "-hide_banner", "-v", "error", "-loop", "1", "-framerate", str(FPS), "-i",
           job["tex"], "-loop", "1", "-framerate", str(FPS), "-i", job["scan"],
           "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W // 2}x{H // 2}", "-framerate", str(FPS), "-i", "pipe:0",
           "-filter_complex", ";".join(g), "-map", "[vout]", "-frames:v", str(N1 - N0), "-r", str(FPS),
           "-c:v", "libx264", "-preset", "veryfast", "-crf", str(job["crf"]), "-maxrate", "4M", "-bufsize", "8M",
           "-pix_fmt", "yuv420p", "-an", str(out)]
    errf = Path(job["work"]) / f"part-{idx[0]:03d}.err"
    mono = decode(Path(job["audio"])).mean(axis=1)
    layer = fx.Layer(W, H, job["bpm"], job["off"], job["rgb"], secs, mono, FPS, job["n_total"] + 2, int(H * 0.11),
                     style=job.get("world") or "hologram")
    with open(errf, "wb") as ef:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=ef, cwd=job["work"])
        try:
            for k in range(N0, N1 + 2):
                proc.stdin.write(layer.frame(k))
        except (BrokenPipeError, OSError):
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
        code = proc.wait(timeout=job["timeout"])
    if code != 0:
        raise RuntimeError(f"scene part {idx[0]} failed ({code}): " + errf.read_text(errors="replace")[-1500:])
    return str(out)


def workers() -> int:
    """How many parts render side by side: half the cores (each part is one ffmpeg plus one frame
    painter), at least 1, at most 6. ANCHOR_SCENE_WORKERS overrides it."""
    import os
    want = os.environ.get("ANCHOR_SCENE_WORKERS")
    if want:
        return max(1, int(want))
    return max(1, min(6, (os.cpu_count() or 2) // 2))


def render_scene_video(tex: Path, audio: Path, out: Path, accent: str, secs: list[dict], title: str, sub: str,
                       work: Path, *, bpm: float, beat_offset: float, lines: list[dict] | None = None,
                       vertical: bool = False, crf: int = 23, timeout: int = 5400, world: str | None = None) -> dict:
    """The song's scene video, verified against the audio length. ``tex`` is the square artwork.

    The scene filters run on one core each, so a whole song took about 20 min per format on the
    Mac (Anchit, 2026-11-09: "the songs shouldnt take so long"). The scenes are now rendered in
    parts side by side, each part exactly the frames it covers, then joined without re-encoding
    and given the song's audio; the picture is the same frame for frame."""
    from concurrent.futures import ProcessPoolExecutor
    duration = media_summary(audio)["duration"]
    W, H = (1080, 1920) if vertical else (1920, 1080)
    work.mkdir(parents=True, exist_ok=True)
    fr = frames(secs, duration)
    scan = scanlines(W, H, work / f"scan-{W}.png")
    a = _ff(accent)
    write_ass(work / "scenes.ass", accent, W, H, secs, lines or [], title, sub)
    world = world if world in WORLDS else world_for(title)
    looks = assign_looks(secs, world)
    rgb = (int(a[2:4], 16), int(a[4:6], 16), int(a[6:8], 16))
    n_total = round(duration * FPS)
    groups = _parts(fr, workers())
    base = {"W": W, "H": H, "secs": secs, "fr": fr, "looks": looks, "bpm": bpm, "off": beat_offset, "accent": a,
            "duration": duration, "tex": str(Path(tex).resolve()), "scan": str(scan.resolve()), "crf": crf,
            "work": str(work.resolve()), "audio": str(Path(audio).resolve()), "rgb": rgb, "n_total": n_total,
            "timeout": timeout, "world": world}
    log(f"scenes: {len(secs)} scenes in {len(groups)} parts side by side, {W}x{H}, world {world!r}")
    if len(groups) == 1:
        parts = [_render_part({**base, "idx": groups[0]})]
    else:
        with ProcessPoolExecutor(max_workers=len(groups)) as pool:
            parts = list(pool.map(_render_part, [{**base, "idx": g} for g in groups]))
    (work / "parts.txt").write_text("".join(f"file '{Path(p).name}'\n" for p in parts))
    cmd = ["ffmpeg", "-y", "-hide_banner", "-v", "error", "-f", "concat", "-safe", "0", "-i", "parts.txt",
           "-i", str(Path(audio).resolve()), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-t", f"{duration:.3f}",
           "-c:a", "aac", "-b:a", "192k", *AAC_CLEAN, "-ar", "48000", "-movflags", "+faststart",
           str(Path(out).resolve())]
    errf = work / "ffmpeg.err"
    with open(errf, "wb") as ef:
        code = subprocess.run(cmd, stderr=ef, cwd=str(work), timeout=timeout, check=False).returncode
    if code != 0:
        raise RuntimeError(f"scene join failed ({code}): " + errf.read_text(errors="replace")[-1500:])
    for p in parts:
        Path(p).unlink(missing_ok=True)
    scan.unlink(missing_ok=True)
    info = media_summary(out)
    if abs(info["duration"] - duration) > 1.5:
        raise RuntimeError(f"scene render truncated: {info['duration']:.1f}s vs audio {duration:.1f}s")
    return {**info, "scenes": len(secs), "parts": len(groups), "world": world}


def _fonts() -> str:
    from .config import FONTS
    return str(FONTS)
