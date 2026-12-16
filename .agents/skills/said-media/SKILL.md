---
name: said-media
description: Review overlapping dialogue, compare game mixes or check embedded speech in film, episodes and audiobooks.
---

Use the active workspace. If needed, launch the local WebUI once and open the returned private URL locally.

```sh
said ui serve --no-open
```

For games open Compare game mixes. Identify which recording contains which mix. A is original, B is dub. Test the same visible event near both ends. If the second file reaches it 250 ms later, try +250 ms. A changing offset needs another alignment. Check adjacent short cues in sequence. Never infer the listener from one isolated match.

For overlapping takes listen to the full mix, then solo each linked voice. Check interruptions, channel positions and background continuity. For embedded dialogue follow docs/review.md before replacing anything. Keep speech-free intervals intact and check fades on both sides. A difference signal or correlation score cannot prove speech removal.

For narration select the intended stream, verify the transcript and resume from a saved section. Report cue IDs, time ranges, missing audio and uncertain matches. Keep playback, listening approval and in-game acceptance separate.
