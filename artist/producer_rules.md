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

## What the critic cannot do

It hears bounce, repetition, drops, breath and likeness to older songs. It does not hear a missing tune or
a wrong note: measured on bands with the lead taken out, no simple level or tonality figure told them
apart from real songs, so those are held by how the sheet is written and by tests on it. It cannot tell whether a song
moves anybody. No number here should be read as that. The story sounds are synthesised, not recorded.
