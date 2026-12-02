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
            profile_id, data.text, data.style, data.models, data.takes_per_model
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
