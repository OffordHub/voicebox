"""Measure the audible characteristics of a voice and compare two of them.

Used by the Likeness Lab to answer "how does the clone differ from the real
person?" in plain terms: higher or lower, faster or slower, brighter or
darker, breathier or cleaner, more or less melodic.

All measurements are simple, robust signal statistics computed on voiced
speech only (pauses and silence are excluded):

- pitch: median fundamental frequency (Hz), via YIN
- pitch variation: spread of pitch in semitones (monotone vs. melodic)
- speaking rate: words per second of speech, when the transcript is known
- brightness: median spectral centroid (Hz)
- breathiness: median spectral flatness (airy/noisy vs. clean)
- loudness variation: spread of loudness in dB (even vs. dynamic)
- pause ratio: share of the clip that is silence between words
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

SR = 16000
FRAME = 640       # 40 ms
HOP = 320         # 20 ms
F0_MIN, F0_MAX = 60.0, 600.0


@dataclass
class VoiceStats:
    seconds: float
    speech_seconds: float
    pitch_hz: float | None
    pitch_variation_st: float | None
    speaking_rate_wps: float | None
    brightness_hz: float | None
    breathiness: float | None
    loudness_variation_db: float | None
    pause_ratio: float | None

    def to_dict(self) -> dict:
        return asdict(self)


def _frames_db(audio: np.ndarray) -> np.ndarray:
    n = max(1, (len(audio) - FRAME) // HOP + 1)
    idx = np.arange(FRAME)[None, :] + HOP * np.arange(n)[:, None]
    idx = np.clip(idx, 0, len(audio) - 1)
    frames = audio[idx]
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12)
    return 20 * np.log10(rms + 1e-12)


def analyze(audio: np.ndarray, sample_rate: int, transcript: str | None = None) -> VoiceStats:
    """Characteristics of one clip (any sample rate, mono)."""
    import librosa

    audio = np.asarray(audio, dtype=np.float32)
    if sample_rate != SR:
        audio = librosa.resample(audio, orig_sr=sample_rate, target_sr=SR)
    seconds = len(audio) / SR
    if len(audio) < FRAME * 2:
        return VoiceStats(seconds, 0.0, None, None, None, None, None, None, None)

    db = _frames_db(audio)
    floor, loud = np.percentile(db, 5), np.percentile(db, 95)
    threshold = max(floor + 10.0, loud - 30.0) if loud - floor >= 12 else loud - 25.0
    voiced_energy = db > threshold

    f0 = librosa.yin(audio, fmin=F0_MIN, fmax=F0_MAX, sr=SR, frame_length=FRAME * 2, hop_length=HOP)
    n = min(len(f0), len(voiced_energy))
    f0, voiced_energy = f0[:n], voiced_energy[:n]
    # YIN returns a value for every frame; keep loud frames with a plausible pitch.
    pitched = voiced_energy & (f0 > F0_MIN * 1.05) & (f0 < F0_MAX * 0.95)

    speech_seconds = float(voiced_energy.sum() * HOP / SR)

    pitch = variation = None
    if pitched.sum() >= 10:
        voiced_f0 = f0[pitched]
        pitch = float(np.median(voiced_f0))
        semitones = 12 * np.log2(voiced_f0 / pitch)
        # Robust spread: half the 10-90 percentile range, ignoring octave errors.
        semitones = semitones[np.abs(semitones) < 12]
        if len(semitones) >= 10:
            variation = float((np.percentile(semitones, 90) - np.percentile(semitones, 10)) / 2)

    spec = np.abs(librosa.stft(audio, n_fft=FRAME * 2, hop_length=HOP))[:, :n]
    brightness = breathiness = None
    if voiced_energy.sum() >= 10:
        centroid = librosa.feature.spectral_centroid(S=spec, sr=SR)[0][voiced_energy]
        flatness = librosa.feature.spectral_flatness(S=spec)[0][voiced_energy]
        brightness = float(np.median(centroid))
        breathiness = float(np.median(flatness))

    loud_var = float(np.std(db[:n][voiced_energy])) if voiced_energy.sum() >= 10 else None

    rate = None
    words = len((transcript or "").split())
    if words and speech_seconds > 0.5:
        rate = words / speech_seconds

    first = np.argmax(voiced_energy) if voiced_energy.any() else 0
    last = n - np.argmax(voiced_energy[::-1]) if voiced_energy.any() else n
    span = max(1, last - first)
    pause_ratio = float(1.0 - voiced_energy[first:last].sum() / span) if voiced_energy.any() else None

    return VoiceStats(
        seconds=round(seconds, 2),
        speech_seconds=round(speech_seconds, 2),
        pitch_hz=_r(pitch, 1),
        pitch_variation_st=_r(variation, 2),
        speaking_rate_wps=_r(rate, 2),
        brightness_hz=_r(brightness, 0),
        breathiness=_r(breathiness, 4),
        loudness_variation_db=_r(loud_var, 2),
        pause_ratio=_r(pause_ratio, 3),
    )


def _r(x: float | None, digits: int) -> float | None:
    return None if x is None else round(float(x), digits)


def combine(stats: list[VoiceStats]) -> VoiceStats | None:
    """Speech-time-weighted average of several clips (a Persona's samples)."""
    stats = [s for s in stats if s.speech_seconds > 0]
    if not stats:
        return None

    def avg(field: str, digits: int) -> float | None:
        pairs = [(getattr(s, field), s.speech_seconds) for s in stats if getattr(s, field) is not None]
        if not pairs:
            return None
        values, weights = zip(*pairs, strict=True)
        return _r(float(np.average(values, weights=weights)), digits)

    return VoiceStats(
        seconds=round(sum(s.seconds for s in stats), 2),
        speech_seconds=round(sum(s.speech_seconds for s in stats), 2),
        pitch_hz=avg("pitch_hz", 1),
        pitch_variation_st=avg("pitch_variation_st", 2),
        speaking_rate_wps=avg("speaking_rate_wps", 2),
        brightness_hz=avg("brightness_hz", 0),
        breathiness=avg("breathiness", 4),
        loudness_variation_db=avg("loudness_variation_db", 2),
        pause_ratio=avg("pause_ratio", 3),
    )


# ── comparison ──────────────────────────────────────────────────────────────

# key, label, how to express the difference, threshold for "noticeable",
# words for (lower, higher)
_TRAITS = [
    ("pitch_hz", "Pitch", "semitones", 1.0, ("lower", "higher")),
    ("pitch_variation_st", "Pitch variation", "percent", 20.0, ("flatter, more monotone", "more melodic")),
    ("speaking_rate_wps", "Speaking speed", "percent", 10.0, ("slower", "faster")),
    ("brightness_hz", "Brightness", "percent", 12.0, ("darker, more muffled", "brighter, thinner")),
    ("breathiness", "Breathiness", "db", 3.0, ("cleaner, less airy", "breathier, more airy")),
    ("loudness_variation_db", "Loudness variation", "percent", 20.0, ("more even", "more dynamic")),
    ("pause_ratio", "Pauses", "points", 8.0, ("pauses less often", "pauses more often")),
]

# How big a difference has to be before it's "noticeable", per trait (same units as delta).
NOTICEABLE = {key: threshold for key, _label, _unit, threshold, _words in _TRAITS}


def compare(real: VoiceStats, generated: VoiceStats, name: str = "you") -> list[dict]:
    """How *generated* differs from *real*, trait by trait, in plain language."""
    out = []
    for key, label, unit, threshold, (lower, higher) in _TRAITS:
        a, b = getattr(real, key), getattr(generated, key)
        if a is None or b is None or a == 0:
            continue
        if unit == "semitones":
            delta = 12 * np.log2(b / a)
            amount = f"{abs(delta):.1f} semitone{'s' if abs(delta) >= 1.05 else ''}"
        elif unit == "db":
            # Spectral flatness spans orders of magnitude; compare on a log scale
            # and describe it in words rather than a misleading percentage.
            delta = 10 * np.log10(max(b, 1e-9) / max(a, 1e-9))
            amount = "much" if abs(delta) >= 6 else "noticeably"
        elif unit == "points":
            delta = (b - a) * 100
            amount = f"{abs(delta):.0f} points"
        else:
            delta = (b - a) / abs(a) * 100
            amount = f"{abs(delta):.0f}%"
        noticeable = abs(delta) >= threshold
        direction = higher if delta > 0 else lower
        word = direction.split(",")[0]
        if not noticeable:
            summary = f"Close to {name}."
        elif unit == "db":
            summary = f"The clone sounds {amount} {word} than {name}."
        elif unit == "points":
            summary = f"The clone {word} than {name}."
        else:
            summary = f"The clone is {amount} {word} than {name}."
        out.append({
            "key": key,
            "label": label,
            "real": a,
            "generated": b,
            "delta": round(float(delta), 2),
            "unit": unit,
            "noticeable": bool(noticeable),
            "direction": direction if noticeable else "similar",
            "summary": summary,
        })
    return out
