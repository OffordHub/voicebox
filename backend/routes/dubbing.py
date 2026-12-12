"""Translate / Dub endpoints."""

import io
import shutil
import tempfile
import zipfile
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..services import dubbing
from ..services.task_queue import create_background_task

router = APIRouter()

MAX_UPLOAD_BYTES = 2 * 1024**3


class DubSegmentUpdate(BaseModel):
    index: int
    text: str | None = None
    translation: str | None = None
    speaker: int | None = None


class DubUpdate(BaseModel):
    segments: list[DubSegmentUpdate] | None = None
    speaker_profiles: dict[str, str] | None = None
    speakers: list[str] | None = None


class DubSynthesize(BaseModel):
    engine: str | None = None
    original_volume: float = Field(0.0, ge=0.0, le=1.0)


def _get(job_id: str) -> dubbing.DubJob:
    job = dubbing.load_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Dub not found")
    return job


@router.get("/dubs/languages")
async def dub_languages():
    """Languages a dub can be translated into, and which engines speak them."""
    return {
        "languages": [{"code": c, "name": n} for c, n in dubbing.LANGUAGES.items()],
        "engines": {e: sorted(langs) for e, langs in dubbing.ENGINE_LANGUAGES.items()},
    }


@router.post("/dubs")
async def create_dub(
    file: UploadFile = File(...),
    target_language: str = Form(...),
    source_language: str | None = Form(None),
):
    """Upload audio or video to translate. Analysis (phrases, speakers,
    transcript, translation) runs in the background; poll GET /dubs/{id}."""
    suffix = Path(file.filename or "upload").suffix.lower() or ".bin"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        size = 0
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                tmp.close()
                Path(tmp.name).unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail="File is larger than 2 GB")
            tmp.write(chunk)
    try:
        job = dubbing.create_job(Path(tmp.name), file.filename or f"upload{suffix}",
                                 target_language, source_language or None)
    except ValueError as e:
        Path(tmp.name).unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(e)) from e
    create_background_task(dubbing.analyze(job.id))
    return job.to_dict()


@router.get("/dubs")
async def list_dubs():
    return [j.to_dict() for j in dubbing.list_jobs()]


@router.get("/dubs/{job_id}")
async def get_dub(job_id: str):
    return _get(job_id).to_dict()


@router.put("/dubs/{job_id}")
async def update_dub(job_id: str, body: DubUpdate):
    """Edit lines, rename speakers, or choose a Persona for each speaker."""
    try:
        job = dubbing.update_job(
            job_id,
            segments=[s.model_dump(exclude_none=True) for s in body.segments] if body.segments else None,
            speaker_profiles=body.speaker_profiles,
            speakers=body.speakers,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return job.to_dict()


@router.post("/dubs/{job_id}/synthesize")
async def synthesize_dub(job_id: str, body: DubSynthesize):
    """Voice every translated line with its speaker's Persona and build the
    dubbed audio, subtitles and (for video) the dubbed video."""
    try:
        job = dubbing.start_synthesis(job_id, body.engine, body.original_volume)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return job.to_dict()


@router.get("/dubs/{job_id}/clips/{index}")
async def dub_clip(job_id: str, index: int, kind: str = "dub"):
    """One line's audio: ``kind=dub`` (translated) or ``kind=src`` (original)."""
    job = _get(job_id)
    if kind not in ("dub", "src"):
        raise HTTPException(status_code=400, detail="kind must be dub or src")
    path = job.dir / "clips" / f"{kind}_{int(index)}.wav"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Clip not ready")
    return FileResponse(path, media_type="audio/wav")


DOWNLOAD_TYPES = {"audio": "audio/wav", "video": "video/mp4",
                  "srt_original": "application/x-subrip", "srt_translated": "application/x-subrip"}


@router.get("/dubs/{job_id}/download/{kind}")
async def download_dub(job_id: str, kind: str):
    """Download one output (audio, video, srt_original, srt_translated) or
    ``bundle`` — everything in one zip."""
    job = _get(job_id)
    stem = Path(job.filename).stem or "dub"
    tag = f"{stem}.{job.target_language}"
    if kind == "bundle":
        if not job.outputs:
            raise HTTPException(status_code=404, detail="Nothing to download yet")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for name in job.outputs.values():
                p = job.dir / name
                if p.exists():
                    zf.write(p, f"{tag}.{name}")
        buf.seek(0)
        return StreamingResponse(buf, media_type="application/zip",
                                 headers={"Content-Disposition": f'attachment; filename="{tag}.zip"'})
    name = job.outputs.get(kind)
    if kind not in DOWNLOAD_TYPES or not name or not (job.dir / name).exists():
        raise HTTPException(status_code=404, detail="That file isn't available")
    return FileResponse(job.dir / name, media_type=DOWNLOAD_TYPES[kind], filename=f"{tag}.{name}")


@router.delete("/dubs/{job_id}")
async def delete_dub(job_id: str):
    job = _get(job_id)
    if job.status in ("analyzing", "synthesizing"):
        raise HTTPException(status_code=409, detail="Wait for this dub to finish first")
    shutil.rmtree(job.dir, ignore_errors=True)
    return {"deleted": job_id}
