"""Bounded PCM16 delivery for game voice assets. Output grid follows the original."""

from math import gcd


def pcm16(pcm, rate, channels, target_rate, target_channels, *, max_frames):
    try:
        import numpy as np
        from scipy.signal import firwin, resample_poly
    except ImportError as exc:
        raise ValueError("converter") from exc
    if (
        channels not in (1, 2)
        or target_channels not in (1, 2)
        or channels > target_channels
        or not 8000 <= rate <= 192000
        or not 8000 <= target_rate <= 192000
    ):
        raise ValueError("format")
    factor = gcd(rate, target_rate)
    up, down = target_rate // factor, rate // factor
    width = max(up, down)
    samples = np.frombuffer(pcm, dtype="<f4").reshape(-1, channels)
    frames = (len(samples) * up + down - 1) // down
    if not 0 < frames <= max_frames or width > 1024:
        raise ValueError("duration")
    if samples.min() < -1 or samples.max() > 1:
        raise ValueError("peak")
    if rate != target_rate:
        taps = firwin(128 * width + 1, 0.95 / width, window=("kaiser", 10.5))
        samples = resample_poly(
            samples.astype(np.float64), up, down, axis=0, window=taps
        )
    if len(samples) != frames or not np.isfinite(samples).all():
        raise ValueError("converter")
    values = np.rint(samples * 32768)
    if values.min() < -32768 or values.max() > 32767:
        raise ValueError("peak")
    if not values.any():
        raise ValueError("silent")
    encoded = values.astype("<i2")
    if channels != target_channels:
        encoded = np.repeat(encoded, 2, axis=1)
    return encoded.tobytes()
