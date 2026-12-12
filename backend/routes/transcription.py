"""Transcription endpoints."""

import asyncio
import logging
import tempfile
from pathlib import Path

import numpy as np

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from .. import models
from ..services import transcribe
from ..services.task_queue import create_background_task
from ..utils.tasks import get_task_manager

logger = logging.getLogger(__name__)

router = APIRouter()

UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1MB

# Same set profiles.py accepts for voice samples. librosa picks its decoder from the
# file extension, so the temp file has to keep the uploaded one.
ALLOWED_AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac", ".webm", ".opus"}


def _whisper_ready_or_202(model: str | None):
    """Return ``(whisper_model, model_size)`` once the model is cached.

    If it isn't downloaded yet, start the download in the background and raise
    an HTTP 202 the frontend already understands ("downloading, try again").
    """
    from ..backends import WHISPER_HF_REPOS, load_stt_model

    whisper_model = transcribe.get_whisper_model()
    model_size = model if model else whisper_model.model_size

    valid_sizes = list(WHISPER_HF_REPOS.keys())
    if model_size not in valid_sizes:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid model size '{model_size}'. Must be one of: {', '.join(valid_sizes)}",
        )

    already_loaded = whisper_model.is_loaded() and whisper_model.model_size == model_size
    if not already_loaded and not whisper_model._is_model_cached(model_size):
        progress_model_name = f"whisper-{model_size}"
        task_manager = get_task_manager()

        async def download_whisper_background():
            try:
                await load_stt_model(whisper_model, model_size)
                task_manager.complete_download(progress_model_name)
            except Exception as e:
                task_manager.error_download(progress_model_name, str(e))

        task_manager.start_download(progress_model_name)
        create_background_task(download_whisper_background())

        raise HTTPException(
            status_code=202,
            detail={
                "message": f"Whisper model {model_size} is being downloaded. Please wait and try again.",
                "model_name": progress_model_name,
                "downloading": True,
            },
        )
    return whisper_model, model_size


@router.post("/transcribe", response_model=models.TranscriptionResponse)
async def transcribe_audio(
    file: UploadFile = File(...),
    language: str | None = Form(None),
    model: str | None = Form(None),
):
    """Transcribe audio file to text."""
    uploaded_ext = Path(file.filename or "").suffix.lower()
    file_suffix = uploaded_ext if uploaded_ext in ALLOWED_AUDIO_EXTS else ".wav"

    with tempfile.NamedTemporaryFile(suffix=file_suffix, delete=False) as tmp:
        while chunk := await file.read(UPLOAD_CHUNK_SIZE):
            tmp.write(chunk)
        tmp_path = tmp.name

    stt_path = tmp_path
    try:
        from ..utils.audio import load_audio, save_audio

        audio, sr = await asyncio.to_thread(load_audio, tmp_path)
        duration = len(audio) / sr

        # The STT backend (mlx_audio.stt -> miniaudio) only decodes
        # WAV/FLAC/MP3/Vorbis, so browser recordings uploaded as WebM/Opus
        # fail with "unsupported file format" (issue: web-mode dictation).
        # librosa already decoded the file above (it falls back to
        # audioread/ffmpeg for exotic containers), so re-encode that PCM to a
        # temp WAV and hand *that* to Whisper. WAV inputs pass through
        # unchanged.
        if file_suffix != ".wav":
            stt_path = f"{tmp_path}.stt.wav"
            await asyncio.to_thread(save_audio, audio, stt_path, sr)

        whisper_model, model_size = _whisper_ready_or_202(model)
        from ..backends import load_stt_model

        await load_stt_model(whisper_model, model_size)
        text = await whisper_model.transcribe(stt_path, language, model_size)

        return models.TranscriptionResponse(
            text=text,
            duration=duration,
        )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        Path(tmp_path).unlink(missing_ok=True)
        if stt_path != tmp_path:
            Path(stt_path).unlink(missing_ok=True)


def _preferred_stt_model() -> str | None:
    """The Whisper size chosen for dictation (default "turbo"). The transcript
    of a voice sample has to match the audio word for word, so prefer it over
    the small "base" model the STT backend starts with."""
    try:
        from ..database import get_db
        from ..services.settings import get_capture_settings

        db = next(get_db())
        try:
            return get_capture_settings(db).stt_model
        finally:
            db.close()
    except Exception:
        return None


# Most to least accurate; used to fall back to whatever is already downloaded.
_WHISPER_FALLBACK_ORDER = ("turbo", "large", "medium", "small", "base")


def _whisper_for_samples(preferred: str | None):
    """The preferred Whisper size if it's downloaded, otherwise the best one that is.

    A missing preferred model starts downloading in the background so later
    samples use it, but this sample is transcribed now with what's available
    instead of coming back empty. Raises the usual HTTP 202 only when no
    Whisper model is downloaded at all.
    """
    try:
        return _whisper_ready_or_202(preferred)
    except HTTPException as e:
        if e.status_code != 202:
            raise
        whisper_model = transcribe.get_whisper_model()
        for size in _WHISPER_FALLBACK_ORDER:
            loaded = whisper_model.is_loaded() and whisper_model.model_size == size
            if loaded or whisper_model._is_model_cached(size):
                logger.info("Whisper %s still downloading; transcribing sample with %s", preferred, size)
                return whisper_model, size
        raise


@router.post("/samples/prepare", response_model=models.SamplePrepareResponse)
async def prepare_sample(
    file: UploadFile = File(...),
    language: str | None = Form(None),
    model: str | None = Form(None),
    transcribe_audio: bool = Form(True, alias="transcribe"),
    keep_natural: bool = Form(True),
    clean_noise: str = Form("auto"),
):
    """Trim a voice sample to its cleanest 8-20 s, cut only at pauses, and
    transcribe exactly what was kept.

    Zero-shot cloners that read the sample's transcript speak any words the
    transcript is missing before the requested text, so the audio returned
    here and its transcript always cover the same words. The client reviews
    the transcript, then saves the returned audio as the profile sample.
    """
    import base64
    import io

    import soundfile as sf

    from ..utils.audio import load_audio, save_audio
    from ..utils.sample_prep import prepare_reference_sample

    uploaded_ext = Path(file.filename or "").suffix.lower()
    file_suffix = uploaded_ext if uploaded_ext in ALLOWED_AUDIO_EXTS else ".wav"
    with tempfile.NamedTemporaryFile(suffix=file_suffix, delete=False) as tmp:
        while chunk := await file.read(UPLOAD_CHUNK_SIZE):
            tmp.write(chunk)
        tmp_path = tmp.name

    kept_path = f"{tmp_path}.kept.wav"
    try:
        try:
            audio, sr = await asyncio.to_thread(load_audio, tmp_path)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Could not read audio: {e}") from e

        audio = audio - float(np.mean(audio)) if audio.size else audio
        peak = float(np.abs(audio).max()) if audio.size else 0.0
        if peak > 0.95:
            audio = audio * (0.95 / peak)

        # Steady background noise (fan, hiss, hum) gets cloned with the
        # voice, so turn it down first: automatically when it's noticeable,
        # always with clean_noise=on, never with clean_noise=off.
        from ..utils.denoise import measure_noise, reduce_noise, should_clean

        level = await asyncio.to_thread(measure_noise, audio, sr)
        noise_reduced = clean_noise == "on" or (clean_noise == "auto" and should_clean(level))
        if noise_reduced:
            audio = await asyncio.to_thread(reduce_noise, audio, sr)

        prepared = await asyncio.to_thread(
            prepare_reference_sample, audio, sr, keep_natural=keep_natural
        )
        if noise_reduced:
            prepared.notes.append("Turned down steady background noise (hiss, hum, fan).")
        # Transcribe the window as recorded (room tone intact), not the padded
        # copy: Whisper loops on stretches of pure digital silence.
        await asyncio.to_thread(
            save_audio, prepared.transcription_audio, kept_path, prepared.sample_rate
        )

        transcript, status = None, "skipped"
        if transcribe_audio:
            try:
                from ..backends import load_stt_model

                from ..services.refinement import collapse_repetitive_artifacts

                whisper_model, model_size = _whisper_for_samples(model or _preferred_stt_model())
                await load_stt_model(whisper_model, model_size)
                raw = await whisper_model.transcribe(kept_path, language, model_size)
                # Safety net for Whisper's looping hallucinations.
                transcript = collapse_repetitive_artifacts(raw).strip()
                status = "ok"
            except HTTPException as e:
                if e.status_code != 202:
                    raise
                status = "downloading"
            except Exception:
                logger.exception("Transcribing prepared sample failed")
                status = "failed"

        buf = io.BytesIO()
        sf.write(buf, prepared.audio, prepared.sample_rate, format="WAV", subtype="PCM_16")
        return models.SamplePrepareResponse(
            audio_base64=base64.b64encode(buf.getvalue()).decode("ascii"),
            transcript=transcript,
            transcript_status=status,
            original_seconds=prepared.original_seconds,
            kept_seconds=prepared.kept_seconds,
            start_seconds=prepared.start_seconds,
            end_seconds=prepared.end_seconds,
            trimmed=prepared.trimmed,
            notes=prepared.notes,
            noise_reduced=noise_reduced,
            snr_db=level.snr_db,
        )
    finally:
        Path(tmp_path).unlink(missing_ok=True)
        Path(kept_path).unlink(missing_ok=True)
