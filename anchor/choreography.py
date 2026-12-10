"""Beat-following procedural character motion, independent of lyric layout."""
from __future__ import annotations
import math
import numpy as np
from PIL import Image, ImageDraw

def beat_times(mono, sr, bpm, offset=0.0):
    """Track local kick transients around the measured musical grid.
    Keep the grid through quiet passages; limit jitter and preserve increasing time.
    """
    period = 60.0 / max(float(bpm), 1.0)
    hop = max(1, int(sr * .01))
    n = len(mono) // hop
    grid = np.arange(float(offset) - period, len(mono)/sr + 2*period, period)
    if n < 10:
        return grid
    # Measure short-window positive energy changes at 10ms resolution.
    x = np.asarray(mono[:n*hop], dtype=np.float32).reshape(n, hop)
    rms = np.sqrt(np.mean(x*x, axis=1))
    onset = np.maximum(0, np.diff(rms, prepend=rms[0]))
    floor = float(np.percentile(onset, 70))
    beats = []
    for t in grid:
        j = round(t*sr/hop); r = max(1, round(period*.16*sr/hop))
        lo, hi = max(0,j-r), min(n,j+r+1)
        hit = t
        if hi > lo:
            k = lo+int(np.argmax(onset[lo:hi]))
            if onset[k] > max(floor*1.5, 1e-5):
                hit = k*hop/sr
        if beats:
            hit = max(hit, beats[-1]+period*.65)
        beats.append(hit)
    return np.asarray(beats)

def phase_at(t, beats):
    return float(np.interp(t, beats, np.arange(len(beats), dtype=float)-1))

def character(frame, phase, strength, colour, style):
    """Articulated depth-projected silhouette with alternating beat-driven footfalls."""
    h,w = frame.shape[:2]
    im=Image.fromarray(frame); d=ImageDraw.Draw(im)
    s=min(w,h)*.19; cx=w*.72 if w>h else w*.67; ground=h*.72
    gait=math.sin(math.pi*phase); pulse=math.exp(-6*(phase%1))
    # Breakdown movement is subtle; drops activate the full stride.
    gait*=strength; bob=.055*s*abs(gait)
    light=tuple(int(v) for v in colour[:3])+(225,)
    dark=(12,17,28,240)
    def project(x,y,z=0):
        q=1+z*.16
        return (cx+x*s/q,ground-y*s/q-bob)
    def limb(points,width):
        pts=[project(*p) for p in points]
        d.line(pts,fill=light,width=max(2,int(s*width)),joint="curve")
        d.line(pts,fill=dark,width=max(1,int(s*width*.67)),joint="curve")
    for sign in (-1,1):
        step=sign*gait
        limb([(sign*.14,.58,0),(sign*.19,.3,step*.18),(sign*.23,max(0,step)*.10,-step*.35)],.095)
        arm=step*.24
        limb([(sign*.23,1.01,0),(sign*.32,.80,-arm),(sign*.34,.61,arm)],.075)
    d.polygon([project(-.24,1.03),project(.24,1.03),project(.15,.57),project(-.15,.57)],fill=dark,outline=light,width=max(1,int(s*.02)))
    a,b=project(0,1.19);r=s*.115
    d.ellipse((a-r,b-r,a+r,b+r),fill=dark,outline=light,width=max(1,int(s*.025)))
    return np.asarray(im)
