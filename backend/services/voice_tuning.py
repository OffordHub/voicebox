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


def use_suggestion(db: Session, profile_id: str) -> dict:
    """Make the Likeness Lab's suggested model (and reference amount) the default."""
    profile = db.query(DBVoiceProfile).filter_by(id=profile_id).first()
    if profile is None:
        raise LookupError("Profile not found")
    data = read(profile)
    suggestion = data.get("auto_tuned")
    if not suggestion:
        raise ValueError("No suggested model yet; run a comparison first")
    from .profiles import validate_profile_engine

    validate_profile_engine(profile, suggestion["engine"])
    profile.default_engine = suggestion["engine"]
    if suggestion.get("reference_mode"):
        data["reference_mode"] = suggestion["reference_mode"]
    data["auto_tuned"] = {**suggestion, "applied": True}
    write(db, profile, data)
    return data


def set_delivery(db: Session, profile_id: str, delivery: dict | None) -> dict:
    """Expressiveness / pacing / variation for this Persona; None resets to
    the engine's defaults."""
    from ..backends.delivery import clean_delivery

    profile = db.query(DBVoiceProfile).filter_by(id=profile_id).first()
    if profile is None:
        raise LookupError("Profile not found")
    data = read(profile)
    data["delivery"] = clean_delivery(delivery) or None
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
    """The pitch/timing adjustment for this Persona + engine, or None: the
    measured correction (when switched on and measured with the current
    reference amount) plus, for a character voice, its own offset."""
    db = next(get_db())
    try:
        data = get(db, profile_id)
    finally:
        db.close()
    measured = _measured_correction(data, engine)
    variant = data.get("variant")
    if not variant:
        return measured
    combined = {
        "pitch_semitones": (measured or {}).get("pitch_semitones", 0.0) + float(variant.get("pitch_semitones", 0.0)),
        "stretch": (measured or {}).get("stretch", 1.0) * float(variant.get("stretch", 1.0)),
    }
    return None if voice_correction.is_noop(combined) else combined


def _measured_correction(data: dict, engine: str) -> dict | None:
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


def create_variant(
    db: Session,
    parent_id: str,
    name: str,
    pitch_semitones: float = 0.0,
    speed: float = 1.0,
    description: str | None = None,
) -> DBVoiceProfile:
    """A character voice built from another Persona: same samples, plus a
    pitch and speed offset applied to everything it says."""
    import shutil
    import uuid

    from .. import config
    from ..database import ProfileSample as DBProfileSample

    parent = db.query(DBVoiceProfile).filter_by(id=parent_id).first()
    if parent is None:
        raise LookupError("Profile not found")
    if (parent.voice_type or "cloned") != "cloned":
        raise ValueError("Character voices can be made from cloned voices (made from recordings)")
    name = (name or "").strip()
    if not name:
        raise ValueError("Give the character a name")
    if db.query(DBVoiceProfile).filter_by(name=name).first():
        raise ValueError(f"A voice named '{name}' already exists")
    pitch = max(-voice_correction.MAX_VARIANT_PITCH, min(voice_correction.MAX_VARIANT_PITCH, float(pitch_semitones)))
    speed = max(voice_correction.MIN_VARIANT_SPEED, min(voice_correction.MAX_VARIANT_SPEED, float(speed)))

    child = DBVoiceProfile(
        id=str(uuid.uuid4()),
        name=name,
        description=description or f"Character voice based on {parent.name}",
        language=parent.language,
        voice_type="cloned",
        default_engine=parent.default_engine,
        effects_chain=parent.effects_chain,
    )
    parent_tuning = read(parent)
    child.voice_tuning = json.dumps({
        **parent_tuning,
        "auto_tuned": parent_tuning.get("auto_tuned"),
        "variant": {
            "parent_id": parent.id,
            "parent_name": parent.name,
            "pitch_semitones": round(pitch, 2),
            "stretch": round(speed, 3),
        },
    })
    db.add(child)
    db.flush()

    dest_dir = config.get_profiles_dir() / child.id
    dest_dir.mkdir(parents=True, exist_ok=True)
    for sample in db.query(DBProfileSample).filter_by(profile_id=parent.id).all():
        src = config.resolve_storage_path(sample.audio_path)
        if src is None or not src.exists():
            continue
        new_id = str(uuid.uuid4())
        dest = dest_dir / f"{new_id}.wav"
        shutil.copyfile(src, dest)
        db.add(DBProfileSample(
            id=new_id,
            profile_id=child.id,
            audio_path=config.to_storage_path(dest),
            reference_text=sample.reference_text,
            style=getattr(sample, "style", None),
            voiceprint=sample.voiceprint,
            voiceprint_model=sample.voiceprint_model,
            confirmed_by_user=sample.confirmed_by_user,
        ))
    db.commit()
    db.refresh(child)
    return child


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
