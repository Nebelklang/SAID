# Game profiles

`said.game.profile.v1` describes build identity, format evidence and roundtrip status.

```sh
said game profile schema
said game profile template --name synthetic-demo
said game profile template --name unreal-locres-template
said game profile validate --file profile.json
```

## Bring a voice mod to another platform

Start `said ui serve` and select **Port a mod**. The tab works in memory.
Changing files invalidates the previous review. Closing the tab forgets your choices.

1. Choose the game. Type **From PC to PS2 and GameCube**, choose **Find platforms**
   and check **Use selection**. You can also pick each destination yourself.
2. Select your edited file. For an edited AFS or DAT bank, supply its original
   from the same edition. For a single new recording, the original is optional.
   In a linked DubForge project, load a take in **Dialogue**. Select **Use raw
   take for mod** or select **Load used section** first and choose **Use section
   for mod**. This passes the selected audio in memory, at native speed without
   project effects. No dialogue text or folder path is passed to the model.
   Direct FLAC input uses the optional SoundFile decoder. SAID Float32 audition
   WAV and FLAC are input only and are converted to PCM16 for this operation.
3. For each destination, choose its matching original. Use speech or effects
   you may edit. Do not select music, disc images or a full installation.
4. Choose **Identify files**. A signature is a clue. Even a matching filename
   can hide different data. An unknown layout stops the corresponding export.
5. Choose **Check mapping**. Listen to the recording, source and destination.
   The numbers on screen start at 1. Machine reports index entries from 0.
   Choose unresolved entries yourself. Select **Check again** after a change.
6. Confirm only after checking every replacement. Download the ZIP. Each
   platform has its own folder. The ZIP can include original parts of supplied
   banks. Keep it private. Test on a copy before installing. SAID never launches a game.

### What gets verified

- A source bank must have the same entry order and names as its original.
  Moved existing payloads stop the operation. Exact payload matches take
  priority in the destination. A name match or correlation of the two original
  takes is only a suggestion. Ambiguous audio and name conflicts need review.
- The destination determines channel count, sample rate and length. Short
  clips receive trailing silence. Longer clips stop the operation. Stereo to
  mono requires explicit selection and a cancellation check. Conversion
  between grids uses NumPy and SciPy. Lossy codecs require a listening test.
- Each output is read back. Size, timing, codec layout and the untouched spans
  of each archive are checked. The browser verifies the ZIP checksum.
  If one target fails, remove that target or resolve the issue before export.
- `report.json` includes local filenames, checksums and entry decisions.
  `port-profile.json` contains mappings bound to original files and platform
  choices. Load it under **Saved mapping and stereo** when revising a mod.
  Changes to the selected originals or set of source edits invalidate reuse.
  A mapping is data. It grants no permissions and cannot run code.
- Combined input limit 64 MiB. Up to 64 changes, 2,048 bank entries,
  3 million individual samples per clip and 8 million destination samples per pass.
  This workflow edits one matching target file per platform in each pass.

### Check the bank format and edition

Compare an original file from each edition. A shared filename cannot
establish the bank layout, language or target installation path.
Verify the entry and its size against the target before writing a copy.

| Input | Supported case | Stop condition |
| --- | --- | --- |
| Voice file | PCM16 WAV, plain CRI ADX type 3, mono VAGp or mono Nintendo DSP | Unknown variants, loops in compressed input, protected data or invalid header |
| AFS | Version 1, nonoverlapping fixed slots, 2,048-byte alignment | Different required length or unclear directory |
| PS2 DAT | Manually provided matching JSON table with Files, Name, Offset and SizeBytes | Missing table, overlapping ranges or unsupported inner audio |
| GameCube gcaxDTPK | Read-only bank observations following the [documented structure](https://github.com/Exortile/gcaxdtpk) | Writing this bank is unavailable |

The PS2 companion table is external. Offsets and sizes are in bytes. Use the
correct table for this specific file. A well-formed table alone cannot prove
its origin. Generic VAG and DSP support does not establish that a given game
uses either format. No console or retail game compatibility is implied.

### Optional local help

An operator may set `SAID_PORT_ORIGIN` to an existing HTTP loopback origin
on 127.0.0.1 with an explicit port and `SAID_PORT_MODEL` to its model identifier.
The endpoint must support streaming chat completions. No model is downloaded.
**Ask local AI** sends the sentence only after you press it. **Suggest next step**
can send format categories and missing input indicators to that local service.
The service receives no media, hashes, filenames or file paths from the scanner.
Keep private information out of your sentence. Review proposals before applying.
Neither operation approves an export. The manual path works without a model.
