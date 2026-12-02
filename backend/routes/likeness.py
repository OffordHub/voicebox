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
