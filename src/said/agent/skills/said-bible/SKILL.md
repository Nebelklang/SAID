---
name: said-bible
description: Maintain versioned production context.
---

Kinds: world fact, character belief, utterance claim, localization decision. Record source revisions and explicit override targets.

```sh
said bible import --job project --file bible.json
said bible decide --job project --file decision.json --by editor
said bible review --job project
said bible apply --job project --ids scene/line --by editor
```
