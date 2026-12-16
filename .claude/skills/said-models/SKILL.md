---
name: said-models
description: Check a local GGUF, handle checksum mismatches and choose hardware or model downloads.
---

If a file matches a known size but the digest differs, stop. Report the mismatch without guessing why it occurred.

Start with the model inventory and report missing prerequisites. A download is a separate action. Confirm available disk space and the requested variant before starting it.

```sh
said doctor
```

In Models, use the hardware suggestion as a starting point. Keep an explicit selection. Compare the repository, filename, size and destination. Resume the same job after a network interruption. Keep unrelated work moving while the model downloads.

For a trusted local Drama 3 file, enter its path and select Check model files. Wait for identification. A checksum mismatch at a known catalogue size is a stop condition. For other local files the header can identify a possible runtime. Confirm by rendering one sentence with said-speech. Record variant, runtime and backend. Keep the previous working setting until verification succeeds.

A speed comparison needs identical weights, text, settings and cache conditions. Separate first load from repeat runs. Report missing hardware measurements as unknown.
