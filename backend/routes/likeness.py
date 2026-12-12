"""Likeness Lab endpoints."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..services import likeness

router = APIRouter()


@router.get("/history/{generation_id}/likeness", response_model=models.LikenessResponse)
async def get_generation_likeness(generation_id: str, db: Session = Depends(get_db)):
    """How much a generated clip sounds like its Persona: a voiceprint likeness
    score plus a trait-by-trait comparison with the real samples."""
    try:
        result = await asyncio.to_thread(likeness.generation_likeness, db, generation_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return models.LikenessResponse(**result)


# ── auto-compare ────────────────────────────────────────────────────────────


@router.get("/likeness/models", response_model=list[models.LikenessModelOption])
async def list_compare_models():
    """Voice-cloning models and whether each is downloaded (only downloaded
    ones are compared, so a comparison never starts a big download)."""
    from ..services import likeness_compare

    return await asyncio.to_thread(likeness_compare.available_models)


@router.post("/profiles/{profile_id}/likeness/compare", response_model=models.LikenessCompareJob)
async def start_likeness_compare(profile_id: str, data: models.LikenessCompareRequest):
    """Generate one sentence with every downloaded voice model (a few takes
    each), score each take, and rank them. Poll the returned job."""
    from ..services import likeness_compare

    try:
        job = likeness_compare.start_compare(
            profile_id,
            data.text,
            data.style,
            data.models,
            data.takes_per_model,
            reference_modes=data.reference_modes,
            benchmark_generation_id=data.benchmark_generation_id,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return models.LikenessCompareJob(**job.to_dict())


@router.get("/likeness/compare/{job_id}", response_model=models.LikenessCompareJob)
async def get_likeness_compare(job_id: str):
    from ..services import likeness_compare

    job = likeness_compare.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Comparison not found")
    return models.LikenessCompareJob(**job.to_dict())


@router.get("/likeness/compare/{job_id}/{index}/audio")
async def get_likeness_compare_audio(job_id: str, index: int):
    from fastapi.responses import FileResponse

    from ..services import likeness_compare

    job = likeness_compare.get_job(job_id)
    if job is None or not 0 <= index < len(job.takes):
        raise HTTPException(status_code=404, detail="Take not found")
    path = job.audio_path(index)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Audio not ready")
    return FileResponse(path, media_type="audio/wav")


@router.post("/likeness/compare/{job_id}/{index}/apply")
async def apply_likeness_winner(job_id: str, index: int):
    """Make this take's voice model the Persona's default."""
    from ..services import likeness_compare

    try:
        return await asyncio.to_thread(likeness_compare.apply_winner, job_id, index)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.delete("/likeness/compare/{job_id}")
async def delete_likeness_compare(job_id: str):
    """Stop a comparison and delete its test audio."""
    from ..services import likeness_compare

    if not likeness_compare.delete_job(job_id):
        raise HTTPException(status_code=404, detail="Comparison not found")
    return {"deleted": job_id}


# ── per-Persona tuning ──────────────────────────────────────────────────────


def _tuning_response(profile_id: str, data: dict) -> "models.VoiceTuningResponse":
    from ..services import likeness_compare
    from ..utils import voice_correction

    job = likeness_compare.latest_job_for(profile_id)
    return models.VoiceTuningResponse(
        auto_correct=data.get("auto_correct", True),
        auto_tuned=data.get("auto_tuned"),
        corrections={
            engine: {**corr, "summary": voice_correction.describe(corr)}
            for engine, corr in (data.get("corrections") or {}).items()
        },
        running=bool(job and not job.to_dict()["finished"]),
        running_auto=bool(job and job.auto and not job.to_dict()["finished"]),
        reference_mode=data.get("reference_mode") or "all",
        variant=data.get("variant"),
        delivery=data.get("delivery") or None,
    )


@router.get("/profiles/{profile_id}/tuning", response_model=models.VoiceTuningResponse)
async def get_voice_tuning(profile_id: str, db: Session = Depends(get_db)):
    """Best model found by the Likeness Lab and the per-model corrections."""
    from ..database import VoiceProfile as DBVoiceProfile
    from ..services import voice_tuning

    profile = db.query(DBVoiceProfile).filter_by(id=profile_id).first()
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    return _tuning_response(profile_id, voice_tuning.read(profile))


@router.put("/profiles/{profile_id}/tuning", response_model=models.VoiceTuningResponse)
async def update_voice_tuning(
    profile_id: str, data: models.VoiceTuningUpdate, db: Session = Depends(get_db)
):
    """Turn automatic pitch/speed correction on or off, or change how much of
    the Persona's sample audio is cloned from (all / extended / focused)."""
    from ..services import voice_tuning

    try:
        result = voice_tuning.get(db, profile_id)
        if data.auto_correct is not None:
            result = voice_tuning.set_auto_correct(db, profile_id, data.auto_correct)
        if data.reference_mode is not None:
            result = voice_tuning.set_reference_mode(db, profile_id, data.reference_mode)
        if data.reset_delivery:
            result = voice_tuning.set_delivery(db, profile_id, None)
        elif data.delivery is not None:
            result = voice_tuning.set_delivery(db, profile_id, data.delivery)
        if data.use_suggestion:
            result = voice_tuning.use_suggestion(db, profile_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _tuning_response(profile_id, result)


@router.post("/profiles/{profile_id}/variants", response_model=models.VoiceProfileResponse)
async def create_character_voice(
    profile_id: str, data: models.VoiceVariantCreate, db: Session = Depends(get_db)
):
    """Create a character voice from this Persona: same samples, plus a pitch
    and speed offset applied to everything it says."""
    from ..services import profiles, voice_tuning

    try:
        child = voice_tuning.create_variant(
            db, profile_id, data.name, data.pitch_semitones, data.speed, data.description
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return await profiles.get_profile(child.id, db)


@router.put("/profile-order")
async def reorder_personas(data: models.ProfileOrderUpdate, db: Session = Depends(get_db)):
    """Save the order Personas are listed in (drag to reorder on the main page)."""
    from ..services import profiles

    profiles.reorder_profiles(db, data.profile_ids)
    return {"ok": True}
