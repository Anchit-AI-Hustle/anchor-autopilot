"""The producer: the part of a song a text prompt cannot be trusted with.

Anchit, 2026-12-22: "the beats, the drops nothing are unique or good ... song structures are
completely broken - too robotic ... no bounce feeling, no inner connection".

Measured the same day on 22 engine songs against 12 of his own Suno songs: the drums and bass of
two engine songs share 0.43 of their pattern against 0.15 between two of his, and eight bars of an
engine drop repeat almost exactly (0.93). The engine was asked for all of it in one 512-character
caption, so it answered with the average techno loop, and no check listened for groove or hook.

Now each part has one owner and all of them read and write one shared sheet (``score.Score``):

  story.py    what happens to whom, which words are sung in which section, the found sounds
  score.py    groove (drum and bass pattern), hook (melody), arrangement (bar map, drops, fills)
  synth.py    the instruments
  mix.py      plays the sheet: sidechain, automation, transitions, buses
  critic.py   hears only the finished audio, never the plan, and names the part to redo
  room.py     runs them in order and sends the song back until the critic passes it
  engine.py   the singer: ACE-Step sings over the finished backing ("lego" vocals), then the mix
"""
