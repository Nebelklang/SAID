"""Compare digital speaker-channel balance on two isolated dialogue stems."""
from array import array
from math import sqrt
from pathlib import Path
import re
from struct import Struct

from said.review.audio import read_pcm


# WAVEFORMATEXTENSIBLE interleaves speakers in ascending mask-bit order.
LAYOUTS = {
    0x003: ("FL", "FR"),
    0x03F: ("FL", "FR", "FC", "LFE", "BL", "BR"),
    0x60F: ("FL", "FR", "FC", "LFE", "SL", "SR"),
    0x63F: ("FL", "FR", "FC", "LFE", "BL", "BR", "SL", "SR"),
}
ACTIVITY_POWER_FLOOR = 1e-12
ACTIVITY_PEAK_FRACTION = 1e-3


def _read_pinned(path, expected_sha, role):
    if not isinstance(expected_sha, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", expected_sha):
        raise ValueError(f"{role} requires a SHA-256 file pin")
    track = read_pcm(Path(path), include_file_sha256=True)
    if track[0]["file_sha256"] != expected_sha.lower():
        raise ValueError(f"{role} bytes do not match the SHA-256 pin")
    return track


def _energy_windows(pcm, frames, channels, lfe, window_samples):
    frame = Struct("<" + "f" * channels)
    pcm = memoryview(pcm)
    windows = array("d")
    peak = lfe_energy = 0.0
    for start in range(0, frames, window_samples):
        stop = min(start + window_samples, frames)
        energy = [0.0] * channels
        for samples in frame.iter_unpack(pcm[start * frame.size:stop * frame.size]):
            for index, value in enumerate(samples):
                energy[index] += value * value
        if lfe is not None:
            lfe_energy += energy.pop(lfe)
        total = sum(energy)
        power = total / (stop - start)
        peak = max(peak, power)
        windows.extend((power, total, *energy))
    return windows, peak, sqrt(lfe_energy / frames) if lfe is not None else None


def _layout_mask(identity, mask, confirm_stereo_lr):
    if mask is None and identity["channels"] == 2 and confirm_stereo_lr:
        return 0x003
    return mask


def verify(original, replacement, *, original_sha256, replacement_sha256,
           start_sample, max_distance, window_samples=None, confirm_stereo_lr=False):
    """Return a technical comparison of independently identified, aligned stems."""
    if type(start_sample) is not int or start_sample < 0:
        raise ValueError("Timeline start sample must be a nonnegative integer")
    if not 0 <= max_distance <= 1:
        raise ValueError("Maximum directional distance must be in [0, 1]")
    if window_samples is not None and (type(window_samples) is not int or window_samples <= 0):
        raise ValueError("Window size must be a positive number of samples")
    if Path(original).samefile(replacement):
        raise ValueError("Supply separate original and replacement dialogue files")

    source, source_pcm, source_mask = _read_pinned(original, original_sha256, "Original dialogue")
    target, target_pcm, target_mask = _read_pinned(replacement, replacement_sha256, "Replacement dialogue")
    resolved_mask = _layout_mask(source, source_mask, confirm_stereo_lr)
    resolved_target_mask = _layout_mask(target, target_mask, confirm_stereo_lr)
    layout = LAYOUTS.get(resolved_mask)
    if (layout is None or resolved_target_mask != resolved_mask
            or source["channels"] != len(layout) or target["channels"] != len(layout)):
        raise ValueError("Both stems must have the same supported stereo, 5.1 or 7.1 speaker layout")
    rate, frames = source["sample_rate"], source["frames"]
    if (target["sample_rate"], target["frames"]) != (rate, frames):
        raise ValueError("Dialogue stems must share a sample grid")

    if window_samples is None:
        window_samples = max(1, (rate + 25) // 50)
    lfe = layout.index("LFE") if "LFE" in layout else None
    old, old_peak, old_lfe = _energy_windows(source_pcm, frames, len(layout), lfe, window_samples)
    new, new_peak, new_lfe = _energy_windows(target_pcm, frames, len(layout), lfe, window_samples)
    old_gate = max(ACTIVITY_POWER_FLOOR, old_peak * ACTIVITY_PEAK_FRACTION)
    new_gate = max(ACTIVITY_POWER_FLOOR, new_peak * ACTIVITY_PEAK_FRACTION)

    # Store window measurements as packed doubles to bound overhead at fine resolutions.
    row_width = 2 + len(layout) - int(lfe is not None)
    energy_row = Struct("=" + "d" * row_width)
    paired_windows = zip(energy_row.iter_unpack(old), energy_row.iter_unpack(new), strict=True)

    joint = original_only = replacement_only = exceeding = 0
    total_distance = 0.0
    peak_distance = peak_start = first_exceeding = first_unmatched = None
    for window, (left, right) in enumerate(paired_windows):
        left_power, left_total, *left_energy = left
        right_power, right_total, *right_energy = right
        left_active, right_active = left_power > old_gate, right_power > new_gate
        at = start_sample + window * window_samples
        if left_active and right_active:
            joint += 1
            distance = min(1.0, 0.5 * sum(abs(a / left_total - b / right_total)
                                          for a, b in zip(left_energy, right_energy, strict=True)))
            total_distance += distance
            if peak_distance is None or distance > peak_distance:
                peak_distance, peak_start = distance, at
            if distance > max_distance:
                exceeding += 1
                if first_exceeding is None:
                    first_exceeding = at
        elif left_active != right_active:
            original_only += int(left_active)
            replacement_only += int(right_active)
            if first_unmatched is None:
                first_unmatched = at

    active_union = joint + original_only + replacement_only
    if not joint or joint != active_union:
        status = "incomplete_activity"
    elif exceeding:
        status = "distance_exceeded"
    else:
        status = "within_limit"
    return {
        "ok": status == "within_limit",
        "schema": "said.review.dialogue_spatial.v1",
        "evidence_scope": "dialogue_channel_energy_trajectory",
        "status": status,
        "inputs": {
            role: {"file_sha256": identity["file_sha256"], "pcm_sha256": identity["sha256"],
                   "declared_channel_mask": identity.get("channel_mask"),
                   "channel_order_evidence": "wave_channel_mask" if mask else "external_stereo_confirmation"}
            for role, identity, mask in (("original_dialogue", source, source_mask),
                                         ("replacement_dialogue", target, target_mask))
        },
        "sample_rate": rate,
        "frames": frames,
        "start_sample": start_sample,
        "end_sample": start_sample + frames,
        "window_samples": window_samples,
        "channel_mask": resolved_mask,
        "speaker_order": list(layout),
        "coverage": {
            "windows": len(old) // row_width,
            "joint_active_windows": joint,
            "active_union_windows": active_union,
            "original_only_windows": original_only,
            "replacement_only_windows": replacement_only,
            "first_unmatched_start_sample": first_unmatched,
            "fraction_of_active_union": joint / active_union if active_union else None,
        },
        "directional_distance": {
            "limit": max_distance,
            "mean": total_distance / joint if joint else None,
            "maximum": peak_distance,
            "maximum_start_sample": peak_start,
            "exceeding_windows": exceeding,
            "first_exceeding_start_sample": first_exceeding,
        },
        "lfe_rms": {"original_dialogue": old_lfe, "replacement_dialogue": new_lfe} if lfe is not None else None,
    }
