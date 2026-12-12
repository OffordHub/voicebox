"""Gentle background-noise reduction for voice samples.

Steady noise (fan, hiss, hum, air conditioning, laptop whine) in a reference
sample gets cloned along with the voice, so samples are cleaned before
they're saved when the noise is noticeable. This is spectral gating: the
noise's spectrum is measured in the pauses between words, then each
time-frequency bin is turned down by how much of it is noise. The reduction
is capped (never more than ~18 dB) and the gain is smoothed across time and
frequency, which keeps the voice natural instead of watery.

It doesn't remove echo (room reverberation) or other voices; those need a
better recording.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .sample_prep import _frame_db, _speech_mask

AUTO_CLEAN_BELOW_SNR_DB = 28.0   # clean automatically when speech is less than this far above the noise
MAX_REDUCTION_DB = 18.0


@dataclass
class NoiseLevel:
    snr_db: float | None   # speech level above the noise floor; None if it can't be measured
    noise_dbfs: float | None


def measure_noise(audio: np.ndarray, sr: int) -> NoiseLevel:
    audio = np.asarray(audio, dtype=np.float32)
    if audio.size < sr // 2:
        return NoiseLevel(None, None)
    db = _frame_db(audio, sr)
    speech = _speech_mask(db)
    if speech.sum() < 10 or (~speech).sum() < 10:
        return NoiseLevel(None, None)
    noise = float(np.percentile(db[~speech], 50))
    voice = float(np.percentile(db[speech], 50))
    return NoiseLevel(round(voice - noise, 1), round(noise, 1))


def should_clean(level: NoiseLevel) -> bool:
    return level.snr_db is not None and level.snr_db < AUTO_CLEAN_BELOW_SNR_DB and (level.noise_dbfs or -120) > -75


def reduce_noise(audio: np.ndarray, sr: int, strength: float = 1.0) -> np.ndarray:
    """Return *audio* with steady background noise turned down."""
    from scipy.ndimage import uniform_filter
    from scipy.signal import istft, stft

    audio = np.asarray(audio, dtype=np.float32)
    if audio.size < sr // 4:
        return audio
    nper = 1024 if sr >= 32000 else 512
    hop = nper // 4
    _, _, spec = stft(audio, fs=sr, nperseg=nper, noverlap=nper - hop, boundary="even")
    mag = np.abs(spec)

    # Noise spectrum from the quietest frames (pauses between words).
    frame_energy = mag.mean(axis=0)
    quiet = frame_energy <= np.percentile(frame_energy, 20)
    if quiet.sum() < 3:
        return audio
    noise = np.median(mag[:, quiet], axis=1, keepdims=True) + 1e-9

    over = 1.8 * float(np.clip(strength, 0.0, 1.5))
    floor = 10 ** (-MAX_REDUCTION_DB * min(1.0, strength) / 20)
    gain = np.clip((mag - over * noise) / np.maximum(mag, 1e-9), floor, 1.0)
    gain = uniform_filter(gain, size=(3, 5), mode="nearest")
    _, out = istft(spec * gain, fs=sr, nperseg=nper, noverlap=nper - hop, boundary=True)
    out = out[: len(audio)].astype(np.float32)
    if len(out) < len(audio):
        out = np.pad(out, (0, len(audio) - len(out)))
    return out
