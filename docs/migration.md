# Stored text job migration

```sh
said text status --job legacy-project
said text migrate --job legacy-project
said text brief --job legacy-project
```

| State | Behavior |
| --- | --- |
| Legacy `gamedub.text-job.*` | Read without changes |
| Migration | Hash original receipts under `migration/original/`; publish new config last |
| Interrupted | Resume when original and intermediate receipts agree |
| New writes | `said.text.job.v1` and English receipt keys |

Keep the original source at its recorded path. Text, IDs and user values keep their original content.
