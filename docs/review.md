# Listening review

```sh
said review serve --root comparisons
said review state --root comparisons
said review export --root comparisons
```

Use the same comparison roots and observation store to resume. `--output` selects an observation directory. Export writes JSON to standard output.

## Review scope

Check wording, speech starts and ends, internal pauses, natural speech endings and mix against the verified original audio. Use measured engine or edit timing for required cue boundaries. Audio analysis and listening can proceed as soon as the relevant audio and timing are available.

Use picture when it answers a named question, such as a critical visible mouth closure, an ambiguous speaker, a reaction cut or a required on-screen event. Scope the visual check to the relevant cue or scene. Keep a required visual finding open for that scope until it has evidence. Verify the integrated package on the target build before marking it playable. A direct process-audio match establishes audio playback coverage.

Track generated takes, wording passes, approvals and verified target playback separately. Estimate remaining time from the corresponding queue and its measured throughput. State which builds and add-ons have verified inventory coverage.

## Verify an embedded mix

Keep the original music, atmosphere, effects and other voices at their original timing, levels and speaker positions. Carry over protected streams directly when they are separate. For dialogue embedded in the mix, use verified dialogue components on the same timeline before assembling and comparing the delivery.

    said review verify-mix --original-mix stock.wav --original-dialogue stock-dialogue.wav --localized-mix localized.wav --replacement-dialogue localized-dialogue.wav

Use the original and localized mixes and the respective dialogue components at their actual mix gains. Supply aligned RIFF-WAV inputs with the original channel order. Conflicting declared speaker layouts invalidate the comparison, including conflicts between dialogue inputs when the mixes omit a channel mask. The command checks whether the audio left after subtracting the designated dialogue is sample-identical in the canonical float32 decode. It reports changed frames and the first change. It requires a measurable protected signal in the original, so a dialogue-only pair cannot earn mix preservation evidence. Input hashes bind the measurement to the four decoded signals.

Use dialogue components whose separation and alignment have been established. A check of their arithmetic cannot establish separation quality or runtime effects. Use lossless evidence for the sample comparison. For final delivery, also check the decoded package and target playback on the same scene path. Hold a mixed occurrence when its protected content cannot be accounted for.

A matching residual can coexist with different placement or movement of the replacement dialogue. Verify the dialogue trajectory separately with the original emitter or object automation, or compare the independently identified dialogue components on an aligned multichannel timeline. Check direction, channel gain, and relevant spatial effects at the delivery format. Treat a position change as supporting context for speaker attribution alongside the voice and scene evidence.

## Compare dialogue movement

Use the isolated original and replacement dialogue stems for the same occurrence and edit revision. The source and replacement evidence must establish each stem's role, file SHA-256, layout and start sample on the same timeline. Supply the pins from that evidence and lossless WAVs on the same sample grid. The supported WAVEFORMATEXTENSIBLE masks are stereo left/right (`0x3`), rear 5.1 (`0x3f`), side 5.1 (`0x60f`) and 7.1 surround (`0x63f`). A matching channel count alone is insufficient. Use `--confirm-stereo-lr` for a maskless two-channel WAV only when separate evidence confirms left/right order for that exact file. The option never overrides a declared mask. The receipt records the layout basis for each file.

    said review verify-dialogue-spatial --original-dialogue original.wav --original-dialogue-sha256 ORIGINAL_FILE_SHA256 --replacement-dialogue replacement.wav --replacement-dialogue-sha256 REPLACEMENT_FILE_SHA256 --start-sample 24000 --max-distance 0.05

Set `--max-distance` for the intended review. The example value shows the option and carries no delivery tolerance. The default window is the nearest whole-sample size to 20 ms. Use `--window-samples` for an explicitly selected resolution. Windows begin at the pinned timeline start and the last window includes any remaining samples. Each stem's activity uses directional mean-square power above both `1e-12` and 30 dB below its own window peak.

Each jointly active window compares normalized directional channel energies using half the sum of absolute differences. The distance ranges from zero for equal channel balance to one for disjoint channel energy. The receipt includes file and decoded PCM pins, speaker order, comparable and unmatched windows, distance summaries and separate LFE RMS when present. It exits successfully only with some measured directional activity, full joint active-window coverage and every measured distance within the supplied limit.

The command measures digital channel-energy balance at the selected resolution. It checks the supplied file pins. Establish stem isolation and timeline placement from producer or review evidence before using the measurement. Ordinary gameplay assets and audio bank members follow the same rules as scene audio. Once decoded with a verified channel order, a mixed stereo asset provides the left/right balance of the total signal. The dialogue trajectory remains unresolved until independently identified dialogue components are available. For separately available emitter automation, bind and inspect the automation actually used by each render. Speaker identity, phase, spatial perception, protected residual, and final playback have their own acceptance checks.

## Open cases

```json
[{"line":"line-one","folder":"line-one","question":"Which version preserves the pause?","window_s":[0.2,0.6],"candidates":{"baseline":"../takes/base/take.wav","candidate":"../takes/edit/take.wav"},"evidence":[{"path":"evidence.json"}]}]
```

Save as `cases.json`. Candidate paths resolve relative to the manifest. Each case folder holds `original.wav` and one listening copy per candidate, named by its label. Copies must match source PCM. Three or more candidates create all pairs.

For source-only playback of a full scene, add a case such as `{"line":"Full scene","folder":"scene","playback_only":true}` and place `original.wav` in that folder. This case has one playable source and supports the same playback window and loop controls. Comparison decisions are unavailable.

Evidence files stay inside the comparison root and outside folders starting with `_`. Their `candidates` list uses `source` (relative to evidence file), `pcm_sha256` (optional) and `observation`. Bindings: declared-path-only, pcm-match, pcm-mismatch, source-unreadable. A missing source blocks its own case.

### Structured technical evidence

A candidate may include `findings` alongside `source`, `pcm_sha256` and
`observation`. Each field takes an existing receipt or report object.
Use separate evidence files when the findings have separate provenance.

| Field in `findings` | Existing input | Projected information |
| --- | --- | --- |
| `tts_asr_qc` | `gamedubbingpipeline.tts-asr-qc-receipt.v1` | Open pronunciation review from the matching WAV item and checked receipt ID |
| `lab_wording` | Wording report with `status` and optional `recognizers` | Declared wording verdict and recognizer votes |
| `guide_slot_geometry` | Native guide geometry | Fit or overflow for the candidate's sample grid |
| `mix` | `said.review.mix.v1` | Sample comparison for the localized mix's PCM and any separately checked dialogue intervals |

`lab_wording` accepts a `status` of `passed`, `uncertain` or `rejected`.
The optional `recognizers` array contains up to two recorded votes in
recognizer order, using the same values. For example,
`{"status":"uncertain","recognizers":["passed","rejected"]}`.

Technical evidence shows these fields when the candidate PCM matches.
The Audio8 receipt also matches the original WAV file digest. Each field is
checked independently. The view omits transcripts and private report details.
The existing listening decision stays separate from every finding, and the
review stores no production approval.

## Blind cases

| File | Purpose |
| --- | --- |
| `line-one/original.wav` | Reference |
| `line-one/A.wav`, `line-one/B.wav` | Blind copies |
| `_key/key.json` | Optional map: line ID to A/B descriptions |

The key is revealed after a current decision for that case. Resume preserves the decision and playback settings. Path or decoded PCM changes invalidate the current decision. WAV metadata is stripped; sample format remains in the header.

| Browser action | Use |
| --- | --- |
| O, A, B | Play a version |
| Space | Stop |
| Save progress | Persist settings and optional note |
| Choose A, B, equal, neither or unsure | Record the judgment |
