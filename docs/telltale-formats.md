# Telltale format support

SAID uses its own bounded readers, shared audio conversion and edition
comparison. Original files are read-only. Exported archive copies land in
a separate directory. A filename or a catalogue profile is insufficient
evidence of game compatibility.

## Implemented format boundaries

| Format | Local support | Boundary |
| --- | --- | --- |
| VOX / VoiceData | NIBM, 32 kHz mono Speex UWB, 640-sample frames; verified legacy profile and unprotected form; decode and PCM-to-VOX candidate | Other rates, modes, encryption profiles and stereo require their own verified layout. Reencoding is lossy. Matching native grids can reuse the original compressed recording. |
| AUD / AudioData | Recognized NIBM wrappers with a valid embedded Ogg Vorbis stream; decode | May contain music or effects. The wrapper alone does not classify speech. No AUD writer. |
| TTARCH | Validated legacy v2 directory and member reads; replace existing members in a separate archive with the understood layout | Only verified profile and layout. Unknown flags, gaps and footer variants are refused for writing. |
| TTARCH2 | Uncompressed NCTT / 4ATT name and member directory; read and replace existing members | Synthetic archive coverage. Compressed, encrypted and other container variants require their own adapters. |
| LANGDB | Older Western LanguageDatabase class table, numeric IDs, text, prefix and explicit handles when present | A matching numeric filename is a candidate. Empty handles are not invented. Conflicting same-language text stays open. |
| ANM | Verified legacy animation class, mouth and facial key timing; safe uniform duration change for the same performance | Existing original animation may be reused when the resource, chosen language archive and layout agree. Other skeletons, timing layouts, remaster animations and newly spoken words need independent verification. |
| DLG, DLOG, LANDB, CHORE, PTABLE, D3DTX | Identified as dialogue, animation or texture candidates when present | Native editing is not established by detection. |
| FSB / general audio | Existing SAID media preview, where the installed decoder recognizes the stream | The game-specific bank mapping and replacement remain separate. |

The local legacy PC validation exercised real VOX, AUD, language databases,
animations and TTARCH v2 directories. The synthetic NCTT tests verify
offsets and untouched members. No console or remaster runtime validation
is implied.

The game picker lists likely voice candidates and offers available text
references. For cross-edition transfer, first select both editions and review
the path or resource matches. If original animation archives are available,
select their languages. SAID keeps the audio-derived mouth curve separate
from the engine animation. Build new archive copies only after reviewing
the proposed members and disk-space requirement. Game-choreography and
in-game checks remain necessary.

Native audio decoding requires FFmpeg with Speex and Vorbis support. Legacy
protected file-format profiles require the optional cryptography dependency
(`python -m pip install ".[telltale]"` in the same SAID environment).
The game adapter registry can also install that dependency when requested.
No game files, model weights or network account access are built in.

## Technical references and other generations

The following sources document different subsets of the engine. Their
supported games or platforms are not claims about SAID.

- [Telltale Speech Extractor](https://github.com/bgbennyboy/Telltale-Speech-Extractor)
  documents the legacy Speex VOX, Vorbis AUD and later FSB families,
  including differences between early speech versions.
- [TTARCH format notes](https://github.com/Telltale-Modding-Group/ttarch-docs)
  cover legacy and newer archive structures.
- [Telltale Tool Lib](https://github.com/LucasSaragosa/TelltaleToolLib)
  and [Telltale Inspector](https://github.com/LucasSaragosa/TelltaleInspector)
  describe later MetaStream, resource, animation and archive workflows.
- [Telltale Explorer](https://github.com/coccofresco/telltale-explorer)
  describes earlier animation, phoneme-table and archive formats and
  documents the subset tested by that project.
- [TTG Tools](https://github.com/HeitorSpectre/TTG-Tools)
  documents dialogue, texture, font and archive operations across several
  releases. Platform lists differ by resource type.
- [Telltale Texture Tool](https://github.com/Telltale-Modding-Group/Telltale-Texture-Tool)
  covers D3DTX variants for PC and several console and mobile releases.
- [Telltale ToolKit language types](https://github.com/iMrShadow/TelltaleToolKit/tree/main/src/TelltaleToolKit/T3Types/Languages)
  record the resource fields used in later dialogue data.
- [vgmstream format list](https://github.com/vgmstream/vgmstream/blob/master/doc/FORMATS.md)
  covers many audio codecs used by games.

Use these specifications to verify the exact edition, endian mode, codec,
class identifier, resource ID and container before extending an adapter.
