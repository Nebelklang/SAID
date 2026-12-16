"""Advisory cut geometry for one placed recording. No audio access or approval."""
from fractions import Fraction
from math import ceil, isfinite


_FRAME_TOLERANCE = Fraction(1, 100_000)


def _number(value):
    if type(value) not in (int, float) or (type(value) is float and not isfinite(value)):
        raise ValueError("expected a finite number")
    return Fraction(str(value))


def _finite_float(value):
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError("value outside numeric range") from exc
    if not isfinite(result) or (value and not result):
        raise ValueError("value outside numeric range")
    return result


def _source_edge(position, frames):
    nearest = round(position)
    edge = nearest if abs(position - nearest) <= _FRAME_TOLERANCE else ceil(position)
    return min(frames, max(0, edge))


def assess_take_timing(*, offset_s=None, rate, frames, sample_rate, cut_ms, speech_samples=None,
                       sample_margins=False, rounded_fps=None, source_seek_s=None,
                       source_bounds=False):
    """Project half-open source intervals onto [0, cut_ms).

    offset_s places frame zero relative to the cut (positive means later).
    Alternatively, source_seek_s names the source instant at cut zero.
    Positive seek advances into the source. Supply exactly one coordinate.
    rate is the constant playback multiplier, NOT the manifest sample rate.
    speech_samples, if supplied, must be verified for this very recording
    and use the native file-clock fields of the dialogue map.
    Optional sample margins are signed source-frame distances to the cut.
    Negative means beyond that edge. Fractional frames are preserved.
    With source_bounds=True, source includes the half-open [start_frame,
    end_frame) range for the supplied cut. Equal edges mean no samples.
    State describes continuous time. Finding requests boundary review if
    the implied partial cut keeps all or none of the relevant sample frames.
    The frame clock affects uncertainty only, never these source indices.
    Set rounded_fps only for offset and cut length independently rounded to
    nearest video frames. Do not pass it for exact timeline coordinates.
    """
    if any(type(x) is not int or x <= 0 for x in (frames, sample_rate)):
        raise ValueError("positive integer frames and sample_rate required")
    if (offset_s is None) == (source_seek_s is None):
        raise ValueError("specify either timeline offset or source seek")
    speed, cut = _number(rate), _number(cut_ms)
    if speed <= 0 or cut <= 0:
        raise ValueError("positive rate and cut_ms required")
    origin = 1000 * (_number(offset_s) if source_seek_s is None else -_number(source_seek_s) / speed)
    step = 1000 / (sample_rate * speed)

    error = tail_error = 0
    if rounded_fps is not None:
        fps = _number(rounded_fps)
        if fps <= 0 or cut * fps <= 500:
            raise ValueError("invalid or unresolved frame clock")
        half = 500 / fps
        error = half if source_seek_s is None else half / speed
        tail_error = error + half

    def project(first, stop, *, bounds=False):
        start, end = origin + first * step, origin + stop * step
        duration = end - start
        # Count only the part of the interval outside, never an intervening gap.
        head = min(duration, max(0, -start))
        tail = min(duration, max(0, end - cut))
        inside = duration - head - tail
        # A rounded offset can move either word edge by half a frame.
        # At the far edge the cut length has its own half-frame uncertainty.
        if error and (start - error < 0 <= start + error
                      or end - error <= 0 < end + error
                      or end - tail_error <= cut < end + tail_error
                      or start - tail_error < cut <= start + tail_error):
            state = "boundary_review"
        elif not inside:
            state = "outside"
        elif not (head or tail):
            state = "contained"
        elif max(head, tail) <= step * _FRAME_TOLERANCE:
            # Numeric residue within the manifest grid tolerance (1e-5 frame).
            state = "boundary_review"
        else:
            state = "overhang"
        start_ms, end_ms = _finite_float(start), _finite_float(end)
        if start_ms >= end_ms:
            raise ValueError("projected interval loses precision in milliseconds")
        result = {"state": state, "start_ms": start_ms, "end_ms": end_ms,
                  "head_ms": _finite_float(head), "tail_ms": _finite_float(tail),
                  "inside_ms": _finite_float(inside)}
        if sample_margins or bounds:
            lead, trail = start / step, (cut - end) / step
            if sample_margins:
                result.update(head_margin_samples=_finite_float(lead),
                              tail_margin_samples=_finite_float(trail))
            if bounds:
                # Invert both margins before conversion to float or integer.
                result.update(start_frame=_source_edge(first - lead, frames),
                              end_frame=_source_edge(stop + trail, frames))
        return result

    # Keep continuous geometry for diagnostics but verify categorical warnings
    # against the same discrete indices returned to the edit adapter.
    source = project(0, frames, bounds=True)
    lo, hi = source["start_frame"], source["end_frame"]
    if not source_bounds:
        del source["start_frame"], source["end_frame"]
    speech = None
    if speech_samples is not None:
        fields = {"start_sample", "end_sample", "sample_rate"}
        if (not isinstance(speech_samples, dict) or set(speech_samples) != fields
                or any(type(v) is not int for v in speech_samples.values())
                or speech_samples["sample_rate"] != sample_rate):
            raise ValueError("expected native speech_samples on this source clock")
        first, stop = speech_samples["start_sample"], speech_samples["end_sample"]
        if not 0 <= first < stop <= frames:
            raise ValueError("speech_samples outside source")
        speech = project(first, stop)

    focus = speech if speech is not None else source
    if focus["state"] == "contained":
        finding = "contained" if source["state"] in ("contained", "boundary_review") else "outside_speech_only"
    elif focus["state"] == "boundary_review":
        finding = "boundary_review"
    else:
        finding = ("speech_" if speech is not None else "source_") + focus["state"]
    if finding in ("source_overhang", "speech_overhang", "outside_speech_only"):
        a, b = (first, stop) if finding == "speech_overhang" else (0, frames)
        retained = min(hi, b) - max(lo, a)
        if retained <= 0 or retained == b - a:
            finding = "boundary_review"
    return {"finding": finding, "source": source, "speech": speech}


def take_timing_status(*, frames=None, sample_rate=None, offset_s=None, rate=None,
                       cut_ms=None, verified_speech_samples=None, rounded_fps=None, source_seek_s=None):
    """Short text-free UI status. Never infer speech from file or video duration."""
    if (any(v is None for v in (frames, sample_rate, rate, cut_ms))
            or (offset_s is None and source_seek_s is None)):
        return {"basis": "unknown", "finding": "missing_metadata"}
    try:
        report = assess_take_timing(
            frames=frames, sample_rate=sample_rate, offset_s=offset_s, rate=rate,
            cut_ms=cut_ms, speech_samples=verified_speech_samples,
            rounded_fps=rounded_fps, source_seek_s=source_seek_s)
    except ValueError:
        return {"basis": "unknown", "finding": "invalid_metadata"}
    return {"basis": "source_only" if report["speech"] is None else "verified_speech",
            "finding": report["finding"]}
