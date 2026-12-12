"""Per-Persona delivery settings: how a voice performs, not who it is.

The Likeness Lab lets users set, per Persona:

- ``exaggeration`` (Expressiveness): calm, flat delivery <-> animated
- ``cfg_weight`` (Pacing): lower is looser and more conversational, higher is
  more deliberate and evenly punctuated
- ``temperature`` (Variation): steadier <-> more varied between takes

They travel to the engine inside the voice prompt as ``voice_prompt["delivery"]``
and override the engine's defaults. A real user found Chatterbox on Mac (whose
MLX defaults use exaggeration 0.1) sounded "depressed" and over-punctuated
next to his naturally animated voice.
"""

from __future__ import annotations

# Allowed ranges (the UI uses the same ones).
RANGES = {
    "exaggeration": (0.05, 1.2),
    "cfg_weight": (0.1, 1.0),
    "temperature": (0.4, 1.2),
}


def clean_delivery(delivery: dict | None) -> dict:
    """Only known keys, clamped to safe ranges; None/empty means engine defaults."""
    out = {}
    for key, (lo, hi) in RANGES.items():
        value = (delivery or {}).get(key)
        if value is None:
            continue
        try:
            out[key] = round(min(hi, max(lo, float(value))), 3)
        except (TypeError, ValueError):
            continue
    return out


def apply_delivery(defaults: dict, delivery: dict | None) -> dict:
    """Engine defaults overridden by the Persona's delivery settings (only
    keys the engine already uses)."""
    params = dict(defaults)
    for key, value in clean_delivery(delivery).items():
        if key in params:
            params[key] = value
    return params
