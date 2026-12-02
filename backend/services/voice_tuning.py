"""Per-Persona voice tuning: best model choice and automatic corrections.

Stored as JSON in ``profiles.voice_tuning``::

    {
      "auto_correct": true,
      "corrections": {"qwen": {"pitch_semitones": 2.0, "stretch": 0.76, "takes": 2, "updated": ...}},
      "auto_tuned": {"engine": "chatterbox", "label": "...", "score": 93, "ran_at": ...}
    }

Corrections come from likeness comparisons (services/likeness_compare.py) and
are applied after generation by :func:`apply_for_profile`.
"""

from __future__ import annotations

import json
import logging
import time

import numpy as np
from sqlalchemy.orm import Session

from ..database import VoiceProfile as DBVoiceProfile, get_db
from ..utils import voice_correction

logger = logging.getLogger(__name__)


def _default() -> dict:
    from .sample_selection import DEFAULT_REFERENCE_MODE

    return {
        "auto_correct": True,
        "corrections": {},
        "auto_tuned": None,
        "reference_mode": DEFAULT_REFERENCE_MODE,
    }


def read(profile: DBVoiceProfile | None) -> dict:
    data = _default()
    raw = getattr(profile, "voice_tuning", None) if profile is not None else None
    if raw:
        try:
            data.update(json.loads(raw))
        except (TypeError, ValueError):
            logger.warning("Ignoring unreadable voice_tuning for profile %s", getattr(profile, "id", "?"))
    return data


def write(db: Session, profile: DBVoiceProfile, data: dict) -> None:
    profile.voice_tuning = json.dumps(data)
    db.commit()


def get(db: Session, profile_id: str) -> dict:
    return read(db.query(DBVoiceProfile).filter_by(id=profile_id).first())


def set_auto_correct(db: Session, profile_id: str, enabled: bool) -> dict:
    profile = db.query(DBVoiceProfile).filter_by(id=profile_id).first()
    if profile is None:
        raise LookupError("Profile not found")
    data = read(profile)
    data["auto_correct"] = bool(enabled)
    write(db, profile, data)
    return data


def set_reference_mode(db: Session, profile_id: str, mode: str) -> dict:
    from .profiles import clear_profile_cache
    from .sample_selection import REFERENCE_MODES

    if mode not in REFERENCE_MODES:
        raise ValueError(f"Unknown reference amount '{mode}'")
    profile = db.query(DBVoiceProfile).filter_by(id=profile_id).first()
    if profile is None:
        raise LookupError("Profile not found")
    data = read(profile)
    data["reference_mode"] = mode
    write(db, profile, data)
    clear_profile_cache(profile_id)
    return data


def record_comparison(
    db: Session,
    profile_id: str,
    differences_by_engine: dict[str, list[list[dict]]],
    winner: dict | None = None,
    set_default_if_unset: bool = False,
    reference_mode: str | None = None,
) -> dict:
    """Save per-engine corrections measured by a comparison; optionally make
    the winner the default engine when the user hasn't chosen one."""
    profile = db.query(DBVoiceProfile).filter_by(id=profile_id).first()
    if profile is None:
        raise LookupError("Profile not found")
    data = read(profile)
    now = time.time()
    for engine, takes in differences_by_engine.items():
        if takes:
            corr = voice_correction.derive_correction(takes)
            corr["updated"] = now
            corr["reference_mode"] = reference_mode or data.get("reference_mode")
            data["corrections"][engine] = corr
    if winner:
        data["auto_tuned"] = {**winner, "ran_at": now}
        if set_default_if_unset and not profile.default_engine:
            profile.default_engine = winner["engine"]
            if winner.get("reference_mode"):
                data["reference_mode"] = winner["reference_mode"]
            data["auto_tuned"]["applied"] = True
    write(db, profile, data)
    return data


def correction_for(profile_id: str, engine: str) -> dict | None:
    """The active correction for this Persona + engine, or None."""
    db = next(get_db())
    try:
        data = get(db, profile_id)
    finally:
        db.close()
    if not data.get("auto_correct", True):
        return None
    corr = data.get("corrections", {}).get(engine)
    if corr is None or voice_correction.is_noop(corr):
        return None
    # A correction measured with a different reference amount doesn't apply.
    # Corrections saved before reference amounts existed were measured with
    # the best ~10 s of samples ("focused").
    measured = corr.get("reference_mode") or "focused"
    if measured != data.get("reference_mode"):
        return None
    return corr


def apply_for_profile(profile_id: str, engine: str, audio: np.ndarray, sample_rate: int) -> np.ndarray:
    """Apply the Persona's saved correction for *engine* (no-op if none)."""
    try:
        corr = correction_for(profile_id, engine)
    except Exception:
        logger.exception("Could not read voice correction")
        return audio
    if corr is None:
        return audio
    logger.info("Applying voice correction for %s/%s: %s", profile_id, engine, voice_correction.describe(corr))
    return voice_correction.apply_correction(audio, sample_rate, corr)
