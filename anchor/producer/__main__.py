"""Try the room on one song, without the daily run.

  python -m anchor.producer play starve-the-envy --bpm 150 --key "D minor" --group rap --out out/envy
  python -m anchor.producer sing out/envy take.wav
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .. import songbook
from ..audio import decode, encode_mp3
from ..music import write_wav
from . import mix, score, story, voice


def sheet_of(a) -> score.Score:
    song = songbook.find(a.song)
    return score.write(song.title, bpm=a.bpm, key=a.key, seed=a.seed, group=a.group, lane=a.lane, shape=a.shape,
                       words=story.words_for(song), foley=story.foley_for(song), want_s=a.length)


def main() -> None:
    p = argparse.ArgumentParser(prog="anchor.producer")
    sub = p.add_subparsers(dest="do", required=True)
    q = sub.add_parser("play")
    q.add_argument("song")
    q.add_argument("--bpm", type=float, default=150)
    q.add_argument("--key", default="A minor")
    q.add_argument("--group", default="hardtech")
    q.add_argument("--lane", default="")
    q.add_argument("--shape", default="classic")
    q.add_argument("--seed", type=int, default=1)
    q.add_argument("--length", type=float, default=185)
    q.add_argument("--out", type=Path, required=True)
    q = sub.add_parser("sing")
    q.add_argument("out", type=Path)
    q.add_argument("take", type=Path)
    a = p.parse_args()
    if a.do == "play":
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "args.json").write_text(json.dumps({k: v for k, v in vars(a).items() if k not in ("out", "do")}))
        s = sheet_of(a)
        r = mix.play(s)
        files = {"song": r["mix"], "backing": r["backing"], "under": voice.backing_for(s, r["backing"])}
        (a.out / "voice.json").write_text(json.dumps(voice.request(s), indent=2))
    else:
        s = sheet_of(argparse.Namespace(**json.loads((a.out / "args.json").read_text())))
        under = decode(a.out / "under.mp3")
        v, left = voice.alone(decode(a.take), under, a.out / "sep")
        print(f"band left in the take: {left:.2f}")
        files = {"sung": mix.play(s, voice=voice.place(s, v))["mix"]}
    for name, x in files.items():
        write_wav(a.out / f"{name}.wav", x)
        encode_mp3(a.out / f"{name}.wav", a.out / f"{name}.mp3", 320)
        (a.out / f"{name}.wav").unlink()


if __name__ == "__main__":
    main()
