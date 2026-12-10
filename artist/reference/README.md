# ANCHOR reference set (2026-12-11)

Four user-supplied masters, measured on the final audio: Lucky Drawer (extended),
Built Through the Fire (extended), Lost, The Vibe. The JSON records duration,
estimated tempo, onset support, detected lyric count, loudness, true peak and
continuity. Detected word counts are ASR observations, not verified transcripts.
The .npz files contain compact loudness/spectral-sequence fingerprints (no source
audio), compared against every new candidate by the existing originality gate.

Production lessons: clear rap pockets, whispered builds, chanted hooks, memorable
melodic development and contrasting drops. Keep the lane-specific tempo, drum,
bass, lead, melody and harmony selection. Instrumental tracks need no invented
vocals. Reference mastering measurements are observations, not target values;
Lost exceeds 0 dBTP, so do not relax the existing mastering gate to match it.

The shared scene renderer follows locally detected onsets with beat-driven
character poses. The lyric layer is stationary and karaoke colour is timed to
word timestamps; human lyric/timing review remains necessary. This is reference
conditioning and QC, not model-weight training.
