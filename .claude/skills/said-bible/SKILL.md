---
name: said-bible
description: Review local project Bible decisions, character relationships and situational address.
---

For shared franchise records use said-profiles-bible. For a question about an exception, explain its scope without writing a decision. A single shout does not prove a permanent change.

Use this for a local project Bible. Shared catalogue contributions belong in SAID Profiles. The commands below are separate choices. Review current decisions first. Import or apply only on request, with real IDs and reviewer attribution. Check who speaks to whom, the scene, urgency, character habits and explicit project rules. Keep uncertain addressees unresolved. Review again after any change and compare the affected lines.

Kinds: world fact, character belief, utterance claim, localization decision. Record source revisions and explicit override targets.

```sh
said bible import --job project --file bible.json
said bible decide --job project --file decision.json --by editor
said bible review --job project
said bible apply --job project --ids scene/line --by editor
```
