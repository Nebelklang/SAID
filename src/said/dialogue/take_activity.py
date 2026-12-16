"""Read-only measurements on bounded, interleaved Float32 LE cut windows.

These are signal descriptors. They do not identify speech, silence by ear,
a speaker or the cause of an excursion. Caller binds the recording and clock.
"""
from math import isfinite, log10, sqrt
from struct import Struct

from .take_timing import _finite_float, _number


def _db(amplitude):
    # JSON-safe: zero has no finite logarithm.
    return 20 * log10(amplitude) if amplitude else None


def _measure(pcm, start, count, layout, hz, head):
    # The spatial review's channel powers include DC. Here a separate
    # per-channel reference is needed, especially for sparse transients.
    channels = layout.size // 4
    totals = [0.0] * channels
    peaks = [0.0] * channels
    nonzero = 0
    nearest = None
    for i, frame in enumerate(layout.iter_unpack(pcm)):
        if any(frame):
            nonzero += 1
            if head or nearest is None:
                nearest = start + i
        for c, value in enumerate(frame):
            if not isfinite(value):
                raise ValueError("nonfinite PCM")
            totals[c] += value
            peaks[c] = max(peaks[c], abs(value))

    means = [v / count for v in totals]
    energies = [0.0] * channels
    ac_peaks = [0.0] * channels
    locations = [None] * channels
    for i, frame in enumerate(layout.iter_unpack(pcm)):
        for c, value in enumerate(frame):
            delta = abs(value - means[c])
            energies[c] += delta * delta
            if delta > ac_peaks[c]:
                ac_peaks[c], locations[c] = delta, start + i

    stats = []
    sustained = False
    transient = False
    for c, mean in enumerate(means):
        peak, at, energy = ac_peaks[c], locations[c], energies[c]
        rms = sqrt(energy / count)
        # Equivalent full-peak frames, not a duration estimate.
        support = energy / (peak * peak) if peak else 0.0
        impulse = peak >= 0.001 and support <= min(count / 10, max(2, hz / 1000))
        transient |= impulse
        sustained |= rms >= 0.001 and not impulse
        stats.append({"peak_dbfs": _db(peaks[c]), "mean": mean,
                      "ac_rms_dbfs": _db(rms), "ac_peak_dbfs": _db(peak),
                      "ac_peak_frame": at, "impulse_like": impulse, "equivalent_peak_frames": support})

    if not nonzero:
        signal = "digital_silence"
    elif count == 1:
        signal = "single_frame"
    elif not any(ac_peaks):
        signal = "constant_dc"
    elif sustained:
        signal = "activity"
    elif transient:
        signal = "impulse_like"
    else:
        signal = "low_level"
    return {"signal": signal, "channels": stats, "nonzero_frames": nonzero,
            "nearest_nonzero_frame": nearest}


def _edge_detail(result, pcm, layout, hz, before, speed, fine_edges):
    """Nested cut-clock windows on the removed side only."""
    removed = result["removed_frames"]
    observed = result["observed_frames"]
    measurement = result["measurement"]
    nearest = measurement["nearest_nonzero_frame"] if observed else None
    if nearest is None:
        zeros = observed
    elif before:
        zeros = result["end_frame"] - 1 - nearest
    else:
        zeros = nearest - result["start_frame"]
    result["edge_zero_frames"] = zeros if observed else None
    result["edge_zero_ms"] = _finite_float(1000 * zeros / (hz * speed)) if observed else None
    result["zero_run_lower_bound"] = bool(observed and nearest is None and observed < removed)

    windows = result["edge_windows"] = []
    for ms in ((20, 50, 100, 5) if fine_edges else (20, 50, 100)):
        # Floor to whole source frames so an event just outside cannot leak in.
        target = (ms * hz * speed) // 1000
        available = min(removed, target)
        count = min(observed, available)
        row = dict(ms=ms, target_frames=target, available_frames=available,
                   observed_frames=count, coverage=result["coverage"], measurement=None)
        windows.append(row)
        if not target and removed:
            row["coverage"] = "subframe"
        if not count:
            continue
        skip = observed - count if before else 0
        start = result["start_frame"] + skip
        row.update(start_frame=start, end_frame=start + count,
                   coverage="complete" if count == available else "partial")
        if count == observed:
            row["measurement"] = measurement
        else:
            part = memoryview(pcm)[skip * layout.size:(skip + count) * layout.size]
            row["measurement"] = _measure(part, start, count, layout, hz, before)


def measure_cut_activity(source, *, frames, sample_rate, channels, head=None, tail=None,
                         edge_rate=None, fine_edges=False):
    """Measure removed PCM next to source_bounds=True edges from assess_take_timing.

    head ends at start_frame. tail begins at end_frame. Each optional window
    is {"start_frame": int, "pcm": bytes}. No bytes are returned or persisted.
    A truncated observation never classifies the entire removed region.
    Pass the actual positive playback multiplier as edge_rate for 20/50/100 ms
    cut-clock readings and the exact digital-zero run next to the retained cut.
    With fine_edges=True an extra 5 ms window follows the original three.
    Omit it for the original report. No inference about voice or audibility.
    """
    if (any(type(x) is not int or x <= 0 for x in (frames, sample_rate, channels))
            or channels > 8 or not isinstance(source, dict)):
        raise ValueError("invalid PCM geometry")
    first, stop = source.get("start_frame"), source.get("end_frame")
    if type(first) is not int or type(stop) is not int or not 0 <= first <= stop <= frames:
        raise ValueError("invalid source bounds")
    layout = Struct("<" + "f" * channels)

    speed = None if edge_rate is None else _number(edge_rate)
    if speed is not None and speed <= 0:
        raise ValueError("edge_rate must be positive")

    if type(fine_edges) is not bool or fine_edges and speed is None:
        raise ValueError("fine_edges requires the cut playback rate")

    def edge(window, lo, hi, before):
        removed = hi - lo
        result = {"removed_frames": removed, "observed_frames": 0,
                  "unobserved_frames": removed, "measurement": None,
                  "coverage": "unmeasured" if removed else "not_cut"}
        if window is None:
            if speed is not None:
                _edge_detail(result, None, layout, sample_rate, before, speed, fine_edges)
            return result
        if not isinstance(window, dict) or set(window) != {"start_frame", "pcm"}:
            raise ValueError("invalid window")
        start, pcm = window["start_frame"], window["pcm"]
        if type(start) is not int or type(pcm) is not bytes:
            raise ValueError("expected frame index and Float32 LE bytes")
        count, rest = divmod(len(pcm), layout.size)
        if rest or not 0 < count <= min(2 * sample_rate, 262144):
            raise ValueError("incomplete or oversized PCM window")
        if count > removed or start != (hi - count if before else lo):
            raise ValueError("window must adjoin cut on removed side")
        result.update(observed_frames=count, unobserved_frames=removed - count,
                      start_frame=start, end_frame=start + count,
                      coverage="complete" if count == removed else "partial",
                      measurement=_measure(pcm, start, count, layout, sample_rate, before))
        if speed is not None:
            _edge_detail(result, pcm, layout, sample_rate, before, speed, fine_edges)
        return result

    report = {"sample_rate": sample_rate, "channels": channels,
              "start_frame": first, "end_frame": stop,
              "head": edge(head, 0, first, True), "tail": edge(tail, stop, frames, False)}
    if speed is not None:
        report["edge_rate"] = edge_rate
    return report
