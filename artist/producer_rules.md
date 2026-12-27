# Producer rules: what the room does, and why

Anchit, 2026-12-22: the beats and drops are not unique or good, structures are broken, it sounds
robotic, there is no story, no bounce, no inner connection. This is what was measured, what the
sources say, and where each rule lives in `anchor/producer/`.

## What was wrong (34 catalogue songs measured, 2026-12-22)

| | Anchit's Suno songs (12) | Old engine songs (22) |
|---|---|---|
| Likeness of one song's groove to another's (1 = same) | 0.15 | 0.43 |
| Same eight bars again inside the loud parts (median) | 0.91 | 0.95 |
| Tempo, median BPM | 149 | 171 |
| Pass the critic below | 12 of 12 | 9 of 22 |

One cause sits under all of it: a whole song was asked for in one 512-character caption. A caption
can ask for a break, a gap or a new groove; nothing made it happen, and no check listened for it.

## Rules

| Rule | Where | Source |
|---|---|---|
| The bass leaves the kick's own sixteenth empty and fills the others | `score.write_groove` | [Attack Magazine](https://www.attackmagazine.com/) beat and bass walkthroughs |
| Medium syncopation makes people want to move; too little or too much does not | `score.pull`, 1.0 to 2.25 | [Witek et al. 2014](https://pmc.ncbi.nlm.nih.gov/articles/PMC3989225/) |
| Feel comes from velocity, ghost notes and tone; timing stays within 10 ms | `offset_ms`, `accent` | [Frontiers 2013](https://doi.org/10.3389/fpsyg.2013.00183), [PMC6025871](https://pmc.ncbi.nlm.nih.gov/articles/PMC6025871/) |
| Swing 50 to 54 percent at 145 BPM and up | `groove["swing"]` | production guides |
| Everything ducks under the kick that really played, back within a sixteenth or two | `mix.Desk.duck` | iZotope, MusicRadar, EDMProd guides |
| Sub leaves 4 to 8 bars before a drop, the build sits lower, the band stops for 2 or 3 beats (only her voice and one story sound may cross them), then hook plus kick on the one | `mix.play` | [Solberg and Dibben 2019](https://eprints.whiterose.ac.uk/145911) on peak experiences and drops |
| Something changes every 8 bars; every 16 the floor goes away for a moment | `breath`, `lull`, `bass_b`, `second` | same guides |
| The second drop is not the first again; the last one adds chords and harmony | `sound["drop2"]`, `final` | same guides |
| A hook repeats a note, leaps once and steps back, and leaves room to breathe | `score.hook_quality` | songwriting research on hooks |
| One scene, one turn, one hook; under 145 sung words; the breakdown must change something (logged as a warning, not refused) | `story.problems` | Pattison's songwriting teaching; BRECVEMA (Juslin) on how music moves people |
| Two sounds in each song are of the things it is about (steps, rain, a match, a door) | `story.foley_for`, `synth.foley` | the film, below |

## "We Are Your Friends" (2015)

No legitimate copy of the script was found, so this comes from an interview with the writer and
director, trailer coverage and reviews, not from the script itself.

- "Sounds have souls": the hero stops copying and builds the last track from sounds of his own life.
  Here: story sounds inside the percussion and alone in the quiet before a drop.
- One human question carries the record ("Are we ever going to be better than this?"). Here: one hook,
  whose meaning changes after the breakdown.
- Its 128 BPM speech is not a rule. Reviewers and DJs disputed it; tempo belongs to the genre.

## The singer

ACE-Step only sings, over the finished band (`voice.py`, the "lego" task), and only the bars with words.
Trials on 2026-12-22 (2B base model, CPU, three songs):

| Settings | Words made out |
|---|---|
| guidance 5, shift 3, 32 steps, with the planner | 57, 71, 74 percent |
| guidance 1, shift 1, 50 steps (the acestep.cpp example) | 10, 19, 29 percent |
| the same without the planner | 10, 29, 29 percent |
| the whole song's backing instead of the sung bars | 22 percent |

Whole-song rehearsals the same night (guidance 5, shift 3, planner, 12 takes): 3 came back as the voice
alone, 9 with the band in them (all 6 takes of the 2B SFT model among them), so `voice.alone` checks and
separates with demucs. In the 3 finished takes 40, 64 and 75 percent of the words were made out, and
nobody sang in the drop or the outro. So she is not asked to: the drop calls with a two-bar phrase
sampled from her own build, and the outro remembers it once, quietly (`voice.chop`).

The first daily run with the producer (2026-12-23) lost one take with 61 percent of the words because
nobody sang the breakdown. So a take is now built as a studio builds one: after the whole take, only the
sections whose words cannot be made out are sung again (up to twice), and each section keeps its
clearest pass (`RoomEngine.sing`, `voice.made_out`).

## Clean, not distorted (Anchit, 2026-12-23: "songs sound too distorted and not as per my taste")

Measured 2026-12-25 on the loud parts. "Squared" is the share of samples within 1 dB of the wave's peak,
"punch" is how far the peak stands over the average.

| | squared | punch |
|---|---|---|
| nine songs of our own desk, the three he disliked among them | 0.41 to 1.12 % | 7.0 to 8.0 dB |
| twelve songs he made and chose himself | 0.07 to 0.25 % | 8.1 to 9.7 dB |
| the same three songs with the same voice after the rebuild | 0.16 to 0.18 % | 9.8 to 10.1 dB |

The cause was the last step of the mix: the kick, bass and rumble went through one overdriven amp and then
the whole band through a second, 2.6 times over full scale. Now nothing is driven there: more room between
kick and bass, headroom, and a limiter that turns a peak down and never cuts it (`synth.limit`). The song
gate refuses more than 0.33 percent squared or less than 8.05 dB of punch, in every genre and from either
engine. The lanes' words "distorted", "screaming" and "clipped" no longer reach the model
(`brief.undistorted`). The gap behind each kick is filled by riding the level of the low end (`synth.hold`), and
a band the gate would refuse is written again before anyone sings (`room.refused`).

## Indian classical instruments (Anchit, the same day)

Every techno and psy song is written in a raga (`india.py`): four minor or two major ones, each with its
own way up. The sitar plays the hook in the drop with slides and grace notes and closes every eight bars
with a run onto Sa; synth and sitar trade the drop; the tabla speaks where the kick is silent and keeps its
left hand off the kick; a tihai lands on the first beat of the drop; bansuri or shehnai sings the breakdown
over a harmonium drone. The notes are CC0 recordings (`anchor/producer/samples/LICENSES.md`). They are
single notes, so slides are made by bending one recording, not by a player's hand.

## What the critic cannot do

It hears bounce, repetition, drops, breath and likeness to older songs. It does not hear a missing tune or
a wrong note: measured on bands with the lead taken out, no simple level or tonality figure told them
apart from real songs, so those are held by how the sheet is written and by tests on it. It cannot tell whether a song
moves anybody. No number here should be read as that. The story sounds are synthesised, not recorded.
