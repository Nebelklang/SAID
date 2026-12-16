"""Verify the protected PCM bed through a dialogue substitution."""
from math import fsum
from operator import index
from struct import iter_unpack

from .audio import pcm_wav, read_pcm


TRACKS = ("original_mix", "original_dialogue", "localized_mix", "replacement_dialogue")


def inspect_preview(spec, *, playback_label=None, path_guard=None):
    """Check all four pinned WAVs and serve only the checked snapshot."""
    snapshots = []
    for path, digest in spec["inputs"].values():
        if path_guard:
            path_guard(path)
        snapshot = read_pcm(path, include_file_sha256=True)
        if snapshot[0]["file_sha256"] != digest:
            raise ValueError("Mix preview input changed")
        snapshots.append(snapshot)
    before, _, after, _ = snapshots
    start, end = spec["window_frames"]
    channels = before[0]["channels"]
    masks = {snapshot[2] for snapshot in snapshots}
    mask = before[2]
    if len(masks) != 1 or (channels > 2 and not mask) or (mask and mask.bit_count() != channels):
        raise ValueError("Mix preview requires a common speaker layout")
    result = verify_snapshots(*snapshots, replacement_intervals=[(start, end)])
    first, last = start * 4 * channels, end * 4 * channels
    original, candidate = memoryview(before[1]), memoryview(after[1])
    if (not result["ok"] or original[:first] != candidate[:first]
            or original[last:] != candidate[last:] or original[first:last] == candidate[first:last]):
        raise ValueError("Mix preview changes audio outside its verified dialogue replacement")
    playable = {"O": before, "A": after}
    audio = {label: item[0] for label, item in playable.items()}
    active = playable.get(playback_label)
    return audio, pcm_wav(active[0], active[1]) if active else None


def protected_frame_ranges(frame_count, replacement_intervals):
    """Return the nonempty complement of verified half-open replacement windows."""
    intervals = []
    for start, end in replacement_intervals:
        if isinstance(start, bool) or isinstance(end, bool):
            raise ValueError("Invalid replacement interval")
        start, end = index(start), index(end)
        if not 0 <= start < end <= frame_count:
            raise ValueError("Replacement interval is outside the sample grid")
        intervals.append((start, end))

    ranges = []
    position = 0
    for start, end in sorted(intervals):
        if position < start:
            ranges.append((position, start))
        position = max(position, end)
    if position < frame_count:
        ranges.append((position, frame_count))
    if not ranges:
        raise ValueError("No protected frames outside replacement intervals")
    return ranges


def verify(original_mix, original_dialogue, localized_mix, replacement_dialogue,
           *, replacement_intervals=None):
    """Read each WAV once and verify the resulting PCM snapshots."""
    return verify_snapshots(
        read_pcm(original_mix), read_pcm(original_dialogue),
        read_pcm(localized_mix), read_pcm(replacement_dialogue),
        replacement_intervals=replacement_intervals,
    )


def verify_snapshots(original_mix, original_dialogue, localized_mix, replacement_dialogue,
                     *, replacement_intervals=None):
    """Check residual and any verified dialogue scope against decoded PCM snapshots."""
    tracks = dict(zip(TRACKS, (original_mix, original_dialogue, localized_mix, replacement_dialogue), strict=True))
    keys = ("sample_rate", "channels", "frames")
    original, _, layout = tracks["original_mix"]
    grid = {key: original[key] for key in keys}
    if any(any(identity[key] != value for key, value in grid.items())
           for identity, _, _ in tracks.values()):
        raise ValueError("Mixes and dialogue must share a sample grid")
    declared_layouts = {mask for _, _, mask in tracks.values() if mask is not None}
    if tracks["localized_mix"][2] != layout or len(declared_layouts) > 1:
        raise ValueError("Mixes and dialogue must share the declared speaker layout")

    samples = [iter_unpack("<f", pcm) for _, pcm, _ in tracks.values()]
    protected_signal = False
    changed_frames = 0
    first_changed_frame = last_changed_frame = None
    maximum = 0.0
    channels = original["channels"]
    for index, ((source,), (old_voice,), (target,), (new_voice,)) in enumerate(zip(*samples, strict=True)):
        protected_signal |= source != old_voice
        if source == target and old_voice == new_voice:
            continue
        # Preserve small differences even when subtracting the dialogue rounds
        # both individual residuals to the same floating-point value.
        difference = fsum((target, -new_voice, -source, old_voice))
        if difference == 0.0:
            continue
        maximum = max(maximum, abs(difference))
        frame = index // channels
        if frame != last_changed_frame:
            if first_changed_frame is None:
                first_changed_frame = frame
            changed_frames += 1
            last_changed_frame = frame

    result = {
        "ok": protected_signal and not changed_frames,
        "schema": "said.review.mix.v1",
        "evidence_scope": "protected_pcm_residual",
        "inputs": {name: audio[0]["sha256"] for name, audio in tracks.items()},
        **grid,
        "channel_mask": layout,
        "protected_signal_present": protected_signal,
        "changed_frames": changed_frames,
        "first_changed_frame": first_changed_frame,
        "max_absolute_difference": maximum,
    }

    if replacement_intervals is not None:
        protected = protected_frame_ranges(grid["frames"], replacement_intervals)
        original_voice = memoryview(tracks["original_dialogue"][1])
        new_voice = memoryview(tracks["replacement_dialogue"][1])
        frame_bytes = 4 * channels
        outside_equal = all(original_voice[start * frame_bytes:end * frame_bytes] ==
                            new_voice[start * frame_bytes:end * frame_bytes]
                            for start, end in protected)
        result["evidence_scope"] = "protected_pcm_residual_and_dialogue_scope"
        result["dialogue_outside_scope_bit_equal"] = outside_equal
        result["ok"] = result["ok"] and outside_equal
    return result
