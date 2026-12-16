---
name: said-print
description: Check manga OCR, comics, illustrated pages, books and EPUB reading order.
---

For imported EPUBs keep the declared order even when it differs from the manga default. Check vertical columns in the source image. OCR fills source text only. Verify each reading before translating and check the target text separately.

Open the existing WebUI or launch it once.

```sh
said ui serve --no-open
```

Choose the work type under New project. Preserve the imported reading order. Only for a new manga without declared order verify right-to-left order and vertical columns. For a comic check grouped bubbles separately from sound effects. In picture books preserve captions and illustrations as separate regions.

Use Import and open. On images use Recognize page with local OCR configured. Check missed regions, names, small annotations and repeated letters against the image. OCR fills source text only. If a reading is uncertain, keep the region pending and show the alternatives.

Review the translation and fit at original size. Check outlines, edges, colour gradients and untouched artwork. Compare the preview against a separately exported copy. Reopen it and verify page order, text and references. In EPUBs check repeated image uses and navigation labels before changing shared content. Report any page requiring manual correction.
