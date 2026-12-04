"""Automatic voice correction: nudge a voice model's output toward the real person.

Likeness comparisons measure, per voice model, how its output differs from
the Persona's real recordings (e.g. Qwen3-TTS came out 2 semitones lower and
31% faster). Those differences are consistent for a given voice + model, so
they can be undone after generation: shift the pitch back and stretch the
timing back, in one high-quality pass (Rubber Band via pedalboard, which
changes speed without changing pitch and vice versa).

Only clear, consistent differences are corrected, and every correction is
capped, so a noisy measurement can never turn a voice into something odd.
"""

from __future__ import annotations

import logging
import statistics

import numpy as np

logger = logging.getLogger(__name__)

MIN_PITCH_SEMITONES = 0.5     # smaller differences aren't audible enough to fix
MAX_PITCH_SEMITONES = 4.0
MIN_RATE_CHANGE = 0.08        # 8% faster/slower
MIN_STRETCH, MAX_STRETCH = 0.75, 1.30
# Character voices (variants) may go further than automatic corrections.
MAX_VARIANT_PITCH = 8.0
MIN_VARIANT_SPEED, MAX_VARIANT_SPEED = 0.7, 1.4


def derive_correction(differences_per_take: list[list[dict]]) -> dict:
    """Correction for one voice model from the trait comparisons of its takes.

    Uses the median across takes so one odd take doesn't drive it. Returns
    ``{"pitch_semitones": float, "stretch": float, "takes": n}``; zeros/1.0
    mean "leave as is".
    """
    pitch_deltas, rate_deltas = [], []
    for diffs in differences_per_take:
        by_key = {d["key"]: d for d in diffs}
        if "pitch_hz" in by_key:
            pitch_deltas.append(float(by_key["pitch_hz"]["delta"]))  # semitones, clone vs real
        if "speaking_rate_wps" in by_key:
            rate_deltas.append(float(by_key["speaking_rate_wps"]["delta"]) / 100.0)  # fraction

    pitch = 0.0
    if pitch_deltas:
        d = statistics.median(pitch_deltas)
        if abs(d) >= MIN_PITCH_SEMITONES:
            pitch = float(np.clip(-d, -MAX_PITCH_SEMITONES, MAX_PITCH_SEMITONES))

    stretch = 1.0
    if rate_deltas:
        d = statistics.median(rate_deltas)
        if abs(d) >= MIN_RATE_CHANGE and d > -0.9:
            # clone speaks (1 + d) x as fast; stretch_factor < 1 slows it down
            stretch = float(np.clip(1.0 / (1.0 + d), MIN_STRETCH, MAX_STRETCH))

    return {
        "pitch_semitones": round(pitch, 2),
        "stretch": round(stretch, 3),
        "takes": len(differences_per_take),
    }


def is_noop(correction: dict | None) -> bool:
    if not correction:
        return True
    return abs(correction.get("pitch_semitones", 0.0)) < 0.05 and abs(correction.get("stretch", 1.0) - 1.0) < 0.005


def apply_correction(audio: np.ndarray, sample_rate: int, correction: dict | None) -> np.ndarray:
    """Shift pitch and timing as described by *correction*. Returns *audio*
    unchanged when there's nothing to do or the processing fails."""
    if is_noop(correction) or audio.size == 0:
        return audio
    pitch = float(correction.get("pitch_semitones", 0.0))
    stretch = float(correction.get("stretch", 1.0))
    try:
        import pedalboard

        out = pedalboard.time_stretch(
            np.asarray(audio, dtype=np.float32)[None, :],
            sample_rate,
            stretch_factor=stretch,
            pitch_shift_in_semitones=pitch,
            high_quality=True,
        )[0]
        return out.astype(np.float32, copy=False)
    except Exception:
        logger.exception("Voice correction failed; returning uncorrected audio")
        return audio


def describe(correction: dict | None) -> str:
    """Plain-language summary, e.g. "pitch +2.0 semitones, 24% slower"."""
    if is_noop(correction):
        return "no correction needed"
    parts = []
    pitch = correction.get("pitch_semitones", 0.0)
    if abs(pitch) >= 0.05:
        parts.append(f"pitch {pitch:+.1f} semitones")
    stretch = correction.get("stretch", 1.0)
    if abs(stretch - 1.0) >= 0.005:
        pct = round(abs(1 - stretch) * 100)
        parts.append(f"{pct}% {'slower' if stretch < 1 else 'faster'}")
    return ", ".join(parts)
