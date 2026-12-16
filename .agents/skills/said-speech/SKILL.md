---
name: said-speech
description: Render a Drama 3 sentence, check timing and compare a finished voice with the raw take.
---

Use said-models for setup. Obtain approved words, voice rights and the available duration. Keep acting instructions out of the spoken text. Replace the sample path, line, seconds and unused WAV path. The preview uses a local model and can build or fetch runtime components.

```sh
said drama preview --model model.gguf --text "Finger weg, Alex!" --seconds 2 --out warning.wav
```

Alternatively use Models > Render speech · Drama 3. Check the actual engine and variant. Both audio.cpp and speech.cpp layouts exist. A Q number cannot identify the layout. Never retry using different weights without approval.

Check the WAV, reported duration and reached_limit. Listen for every word, the final consonant and the intended emphasis. On clipping or overrun revise the wording or delivery. Preserve the dry take. Apply finishing once after voice conversion and before effects. Mark an external voice as final AI speech only when confirmed. A preview does not approve an entire scene.

For a separately requested timing measurement use the same inputs.

```sh
said drama benchmark --model model.gguf --text "Finger weg, Alex!" --seconds 2
```
