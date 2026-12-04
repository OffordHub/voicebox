"""Translate / Dub: re-voice audio or video in another language.

Pipeline (each job lives in ``<data>/dubs/<id>/`` and survives restarts):

1. **Analyze** (background): extract the soundtrack (video via ffmpeg), split
   it into phrases at natural pauses, group phrases by voice (voiceprints),
   transcribe each phrase (Whisper) and translate all of them in one batch
   with the configured LLM. Status becomes ``review``.
2. **Review** (user): edit any line, choose a Persona for each speaker.
3. **Synthesize** (generation queue): speak each translated line with its
   speaker's Persona, speed it up a little when it overruns its original
   slot, place it at the original time, optionally keep the original audio
   quietly underneath, then write the dubbed audio, subtitles in both
   languages and (for video) the dubbed video with subtitles.

Nothing here talks to a cloud service unless the user configured a remote
LLM for translation.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .. import config

logger = logging.getLogger(__name__)

LANGUAGES = {
    "en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
    "pt": "Portuguese", "zh": "Chinese", "ja": "Japanese", "ko": "Korean", "ru": "Russian",
    "ar": "Arabic", "he": "Hebrew", "hi": "Hindi", "nl": "Dutch", "pl": "Polish",
    "sv": "Swedish", "no": "Norwegian", "da": "Danish", "fi": "Finnish", "el": "Greek",
    "tr": "Turkish", "ms": "Malay", "sw": "Swahili",
}
# Which engines can speak which languages (others are English-only).
ENGINE_LANGUAGES = {
    "chatterbox": set(LANGUAGES),
    "qwen": {"zh", "en", "ja", "ko", "de", "fr", "ru", "pt", "es", "it"},
    "omnivoice": set(LANGUAGES),
}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".avi"}
SR = 24000
MAX_SPEEDUP = 1.35          # never speed a line up more than this to fit its slot
LINE_GAP_S = 0.05


@dataclass
class DubSegment:
    index: int
    start: float
    end: float
    speaker: int = 0
    text: str = ""
    translation: str = ""
    status: str = "pending"        # pending | done | failed
    placed_start: float | None = None
    placed_end: float | None = None
    speedup: float | None = None
    error: str | None = None


@dataclass
class DubJob:
    id: str
    filename: str
    source_language: str | None
    target_language: str
    created: float
    status: str = "analyzing"      # analyzing | review | synthesizing | done | failed
    stage: str = ""
    progress: float = 0.0
    error: str | None = None
    has_video: bool = False
    duration: float = 0.0
    segments: list[DubSegment] = field(default_factory=list)
    speakers: list[str] = field(default_factory=list)
    speaker_profiles: dict[str, str] = field(default_factory=dict)  # "0" -> profile_id
    engine: str | None = None
    original_volume: float = 0.0
    outputs: dict[str, str] = field(default_factory=dict)  # kind -> filename

    @property
    def dir(self) -> Path:
        return dubs_dir() / self.id

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / "job.json.tmp"
        tmp.write_text(json.dumps(asdict(self), indent=1))
        tmp.replace(self.dir / "job.json")

    def to_dict(self) -> dict:
        return asdict(self)


def dubs_dir() -> Path:
    return config.get_data_dir() / "dubs"


def load_job(job_id: str) -> DubJob | None:
    if not re.fullmatch(r"[0-9a-f]{12}", job_id or ""):
        return None
    path = dubs_dir() / job_id / "job.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    segments = [DubSegment(**s) for s in data.pop("segments", [])]
    return DubJob(segments=segments, **data)


def list_jobs() -> list[DubJob]:
    root = dubs_dir()
    if not root.exists():
        return []
    jobs = [load_job(p.name) for p in root.iterdir() if p.is_dir()]
    return sorted([j for j in jobs if j], key=lambda j: j.created, reverse=True)


def delete_job(job_id: str) -> bool:
    job = load_job(job_id)
    if job is None:
        return False
    shutil.rmtree(job.dir, ignore_errors=True)
    return True


# ── 1. analyze ──────────────────────────────────────────────────────────────


def create_job(upload_path: Path, filename: str, target_language: str,
               source_language: str | None = None) -> DubJob:
    if target_language not in LANGUAGES:
        raise ValueError(f"Unsupported target language '{target_language}'")
    if source_language and source_language not in LANGUAGES:
        raise ValueError(f"Unsupported source language '{source_language}'")
    job = DubJob(id=uuid.uuid4().hex[:12], filename=Path(filename).name or "upload",
                 source_language=source_language or None, target_language=target_language,
                 created=time.time())
    job.dir.mkdir(parents=True, exist_ok=True)
    ext = Path(filename).suffix.lower() or ".bin"
    dest = job.dir / f"input{ext}"
    shutil.move(str(upload_path), dest)
    job.has_video = ext in VIDEO_EXTS and _has_video_stream(dest)
    job.save()
    return job


def _has_video_stream(path: Path) -> bool:
    from ..utils.ffmpeg import find_ffmpeg

    ffprobe = find_ffmpeg("ffprobe")
    if ffprobe is None:
        return True  # trust the extension
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v", "-show_entries", "stream=codec_type",
             "-of", "csv=p=0", str(path)], capture_output=True, timeout=60, check=False)
        return b"video" in out.stdout
    except Exception:
        return False


def _input_path(job: DubJob) -> Path:
    return next(job.dir.glob("input.*"))


def _extract_audio(job: DubJob) -> np.ndarray:
    from ..utils.audio import load_audio, save_audio
    from ..utils.ffmpeg import find_ffmpeg

    src = _input_path(job)
    wav = job.dir / "original.wav"
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-vn",
             "-ac", "1", "-ar", str(SR), str(wav)], capture_output=True, timeout=1800, check=False)
        if result.returncode != 0:
            raise RuntimeError("Couldn't read the soundtrack: " + result.stderr.decode(errors="replace")[-300:])
        audio, _ = load_audio(str(wav), sample_rate=SR)
    else:
        audio, _ = load_audio(str(src), sample_rate=SR)
        save_audio(audio, str(wav), SR)
    return audio


async def analyze(job_id: str) -> None:
    """Background step 1: segments, speakers, transcripts, translations."""
    from ..utils.audio import save_audio
    from ..utils.segmentation import cluster_speakers, split_into_phrases
    from .refinement import collapse_repetitive_artifacts

    job = load_job(job_id)
    if job is None:
        return
    try:
        job.stage = "Reading the soundtrack"
        job.save()
        audio = _extract_audio(job)
        job.duration = round(len(audio) / SR, 2)

        job.stage = "Finding phrases"
        job.save()
        segs = split_into_phrases(audio, SR)
        if not segs:
            raise RuntimeError("No speech found in this file")
        job.segments = [DubSegment(index=i, start=s.start, end=s.end) for i, s in enumerate(segs)]

        # Group phrases by voice.
        job.stage = "Telling speakers apart"
        job.save()
        vectors = _segment_voiceprints(audio, job.segments)
        labels = cluster_speakers(vectors)
        for seg, lab in zip(job.segments, labels, strict=True):
            seg.speaker = lab
        job.speakers = [f"Speaker {i + 1}" for i in range(max(labels) + 1)]

        # Transcribe each phrase.
        clip_dir = job.dir / "clips"
        clip_dir.mkdir(exist_ok=True)
        whisper, size = await _whisper()
        for i, seg in enumerate(job.segments):
            job.stage = f"Transcribing {i + 1} of {len(job.segments)}"
            job.progress = 0.1 + 0.6 * i / len(job.segments)
            job.save()
            path = clip_dir / f"src_{i}.wav"
            save_audio(audio[int(seg.start * SR):int(seg.end * SR)], str(path), SR)
            raw = await whisper.transcribe(str(path), job.source_language, size)
            seg.text = collapse_repetitive_artifacts(raw or "").strip()
        job.segments = [s for s in job.segments if s.text]
        for i, s in enumerate(job.segments):
            s.index = i
        if not job.segments:
            raise RuntimeError("No words were recognized in this file")

        job.stage = "Translating"
        job.progress = 0.75
        job.save()
        translations = await translate_lines(
            [s.text for s in job.segments], job.source_language, job.target_language
        )
        for seg, tr in zip(job.segments, translations, strict=True):
            seg.translation = tr
        job.status, job.stage, job.progress = "review", "Ready for review", 1.0
        job.save()
    except Exception as e:
        logger.exception("Dub analysis failed for %s", job_id)
        job.status, job.error = "failed", str(e)[:500]
        job.save()


def _segment_voiceprints(audio: np.ndarray, segments: list[DubSegment]) -> list[np.ndarray | None]:
    from . import voiceprint

    if not voiceprint.is_available():
        return [None] * len(segments)
    out = []
    for seg in segments:
        clip = audio[int(seg.start * SR):int(seg.end * SR)]
        try:
            out.append(voiceprint.embed_audio(clip, SR) if len(clip) > SR * 0.8 else None)
        except Exception:
            out.append(None)
    return out


async def _whisper():
    from fastapi import HTTPException

    from ..backends import load_stt_model
    from ..routes.transcription import _preferred_stt_model, _whisper_for_samples

    try:
        model, size = _whisper_for_samples(_preferred_stt_model())
    except HTTPException as e:
        raise RuntimeError("The transcription model is still downloading. Try again in a minute.") from e
    await load_stt_model(model, size)
    return model, size


# ── translation ─────────────────────────────────────────────────────────────


def _language_name(code: str | None) -> str:
    return LANGUAGES.get(code or "", "the original language")


def _system_prompt(source: str | None, target: str) -> str:
    return (
        f"You translate dialogue for dubbing from {_language_name(source)} into {_language_name(target)}. "
        "Translate each numbered line so it sounds natural when spoken aloud, keeps the meaning and "
        "tone, and is about as long as the original so it fits the same time. Keep names as they are. "
        "Reply with ONLY a JSON array of strings, one translation per line, in the same order."
    )


async def translate_lines(lines: list[str], source: str | None, target: str) -> list[str]:
    """Translate *lines* with the configured LLM (local Qwen or a custom
    endpoint such as Claude or OpenAI). Batches lines, falls back to one line
    at a time if a batch reply can't be parsed."""
    from ..backends import load_llm_model
    from . import llm as llm_service

    if source and source == target:
        return list(lines)
    backend = llm_service.get_llm_model()
    size = llm_service.resolve_model_size(backend, None)
    await load_llm_model(backend, size)
    system = _system_prompt(source, target)
    out: list[str] = []
    for start in range(0, len(lines), 20):
        batch = lines[start:start + 20]
        prompt = "\n".join(f"{i + 1}. {line}" for i, line in enumerate(batch))
        reply = await backend.generate(prompt=prompt, system=system, max_tokens=4096,
                                       temperature=0.2, model_size=size)
        parsed = _parse_json_list(reply, len(batch))
        if parsed is None:
            parsed = []
            for line in batch:
                single = await backend.generate(prompt=f"1. {line}", system=system, max_tokens=1024,
                                                temperature=0.2, model_size=size)
                one = _parse_json_list(single, 1)
                parsed.append(one[0] if one else single.strip().strip('"'))
        out.extend(parsed)
    return out


def _parse_json_list(reply: str, expected: int) -> list[str] | None:
    reply = re.sub(r"<think>.*?</think>", "", reply or "", flags=re.S)
    start, end = reply.find("["), reply.rfind("]")
    if start < 0 or end <= start:
        return None
    try:
        items = json.loads(reply[start:end + 1])
    except (ValueError, TypeError):
        return None
    if not isinstance(items, list) or len(items) != expected:
        return None
    return [str(x).strip() for x in items]


# ── 2. review ──────────────────────────────────────────────────────────────


def update_job(job_id: str, segments: list[dict] | None = None,
               speaker_profiles: dict[str, str] | None = None,
               speakers: list[str] | None = None) -> DubJob:
    job = load_job(job_id)
    if job is None:
        raise LookupError("Dub not found")
    if job.status not in ("review", "done", "failed"):
        raise ValueError("This dub can't be edited right now")
    by_index = {s.index: s for s in job.segments}
    for upd in segments or []:
        seg = by_index.get(int(upd.get("index", -1)))
        if seg is None:
            continue
        for key in ("text", "translation"):
            if isinstance(upd.get(key), str):
                setattr(seg, key, upd[key].strip())
        if isinstance(upd.get("speaker"), int) and 0 <= upd["speaker"] < max(1, len(job.speakers)):
            seg.speaker = upd["speaker"]
    if speaker_profiles is not None:
        job.speaker_profiles = {str(k): v for k, v in speaker_profiles.items() if v}
    if speakers is not None and len(speakers) == len(job.speakers):
        job.speakers = [s.strip() or job.speakers[i] for i, s in enumerate(speakers)]
    job.save()
    return job


# ── 3. synthesize ──────────────────────────────────────────────────────────


def start_synthesis(job_id: str, engine: str | None = None, original_volume: float = 0.0) -> DubJob:
    from .task_queue import enqueue_generation

    job = load_job(job_id)
    if job is None:
        raise LookupError("Dub not found")
    if job.status not in ("review", "done", "failed") or not job.segments:
        raise ValueError("This dub isn't ready to be voiced yet")
    missing = [job.speakers[i] for i in sorted({s.speaker for s in job.segments})
               if not job.speaker_profiles.get(str(i))]
    if missing:
        raise ValueError(f"Choose a voice for: {', '.join(missing)}")
    if engine and engine in ENGINE_LANGUAGES and job.target_language not in ENGINE_LANGUAGES[engine]:
        raise ValueError(f"That voice model can't speak {_language_name(job.target_language)}")
    job.engine = engine
    job.original_volume = float(min(1.0, max(0.0, original_volume)))
    job.status, job.stage, job.progress, job.error = "synthesizing", "Queued", 0.0, None
    for seg in job.segments:
        seg.status, seg.error = "pending", None
    job.save()
    enqueue_generation(f"dub-{job.id}", synthesize(job.id))
    return job


def _engine_for(job: DubJob, profile) -> tuple[str, str]:
    from .likeness_compare import available_models

    engine = job.engine or getattr(profile, "default_engine", None) or "chatterbox"
    if engine in ENGINE_LANGUAGES and job.target_language not in ENGINE_LANGUAGES[engine]:
        engine = "chatterbox"
    if engine not in ENGINE_LANGUAGES and job.target_language != "en":
        engine = "chatterbox"
    sizes = [m for m in available_models() if m["engine"] == engine]
    downloaded = [m for m in sizes if m["downloaded"]] or sizes
    return engine, (downloaded[0]["model_size"] if downloaded else "default")


def _load_profiles(speaker_profiles: dict[str, str]) -> dict:
    """speaker key -> Persona row (None when the Persona was deleted)."""
    from ..database import VoiceProfile as DBVoiceProfile, get_db

    db = next(get_db())
    try:
        return {key: db.query(DBVoiceProfile).filter_by(id=pid).first()
                for key, pid in speaker_profiles.items()}
    finally:
        db.close()


async def synthesize(job_id: str) -> None:
    from ..utils.audio import load_audio, save_audio
    from .generation import generate_audio_sync

    job = load_job(job_id)
    if job is None:
        return
    try:
        original, _ = load_audio(str(job.dir / "original.wav"), sample_rate=SR)
        profiles = _load_profiles(job.speaker_profiles)

        lines: list[tuple[DubSegment, np.ndarray]] = []
        for i, seg in enumerate(job.segments):
            job.stage = f"Voicing line {i + 1} of {len(job.segments)}"
            job.progress = 0.9 * i / len(job.segments)
            job.save()
            profile = profiles.get(str(seg.speaker))
            if profile is None or not seg.translation:
                seg.status, seg.error = "failed", "No voice or text for this line"
                continue
            engine, size = _engine_for(job, profile)
            try:
                wav = await generate_audio_sync(
                    profile_id=profile.id, text=seg.translation, language=job.target_language,
                    engine=engine, model_size=size,
                )
                clip_path = job.dir / "clips" / f"dub_{i}.wav"
                clip_path.parent.mkdir(exist_ok=True)
                clip_path.write_bytes(wav)
                clip, _ = load_audio(str(clip_path), sample_rate=SR)
                lines.append((seg, clip))
                seg.status = "done"
            except Exception as e:
                logger.exception("Dub line %s failed", i)
                seg.status, seg.error = "failed", str(e)[:300]

        job.stage = "Mixing"
        job.progress = 0.92
        job.save()
        mix = place_lines(lines, len(original), original, job.original_volume)
        save_audio(mix, str(job.dir / "dub.wav"), SR)
        job.outputs = {"audio": "dub.wav"}
        write_srt(job.segments, job.dir / "subtitles_original.srt", "text", placed=False)
        write_srt(job.segments, job.dir / "subtitles_translated.srt", "translation", placed=True)
        job.outputs["srt_original"] = "subtitles_original.srt"
        job.outputs["srt_translated"] = "subtitles_translated.srt"
        if job.has_video:
            job.stage = "Writing the video"
            job.save()
            mux_video(_input_path(job), job.dir / "dub.wav", job.dir / "subtitles_translated.srt",
                      job.dir / "dubbed.mp4", job.target_language)
            job.outputs["video"] = "dubbed.mp4"
        failed = sum(1 for s in job.segments if s.status == "failed")
        job.status, job.progress = "done", 1.0
        job.stage = f"Done ({failed} line{'s' if failed != 1 else ''} failed)" if failed else "Done"
        job.save()
    except Exception as e:
        logger.exception("Dub synthesis failed for %s", job_id)
        job.status, job.error = "failed", str(e)[:500]
        job.save()


def place_lines(lines: list[tuple[DubSegment, np.ndarray]], length: int,
                original: np.ndarray | None = None, original_volume: float = 0.0) -> np.ndarray:
    """Put each dubbed line at its original start, speeding it up (up to
    MAX_SPEEDUP, pitch unchanged) when it would overrun its slot, and never
    letting two lines overlap. Returns the mixed track."""
    from ..utils.voice_correction import apply_correction

    placed: list[tuple[int, np.ndarray]] = []
    cursor = 0.0
    for seg, clip in sorted(lines, key=lambda x: x[0].start):
        slot = max(0.3, seg.end - seg.start)
        dur = len(clip) / SR
        speed = 1.0
        if dur > slot * 1.03:
            speed = min(MAX_SPEEDUP, dur / slot)
            clip = apply_correction(clip, SR, {"pitch_semitones": 0.0, "stretch": speed})
        start = max(seg.start, cursor)
        seg.placed_start = round(start, 3)
        seg.placed_end = round(start + len(clip) / SR, 3)
        seg.speedup = round(speed, 3)
        cursor = seg.placed_end + LINE_GAP_S
        placed.append((int(start * SR), clip))
    total = max([length] + [s + len(c) for s, c in placed])
    mix = np.zeros(total, dtype=np.float32)
    if original is not None and original_volume > 0:
        mix[:len(original)] += original.astype(np.float32) * original_volume
    for s, c in placed:
        mix[s:s + len(c)] += c
    peak = float(np.abs(mix).max()) if mix.size else 0.0
    if peak > 0.98:
        mix *= 0.98 / peak
    return mix


def _srt_time(t: float) -> str:
    ms = round(max(0.0, t) * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(segments: list[DubSegment], path: Path, field_name: str, placed: bool) -> None:
    blocks = []
    n = 0
    for seg in segments:
        text = getattr(seg, field_name)
        if not text:
            continue
        start = seg.placed_start if placed and seg.placed_start is not None else seg.start
        end = seg.placed_end if placed and seg.placed_end is not None else seg.end
        n += 1
        blocks.append(f"{n}\n{_srt_time(start)} --> {_srt_time(end)}\n{text}\n")
    path.write_text("\n".join(blocks), encoding="utf-8")


def mux_video(video: Path, audio: Path, srt: Path, out: Path, language: str) -> None:
    """Replace the video's soundtrack with the dub and add translated subtitles
    as a selectable track (video copied, not re-encoded)."""
    from ..utils.ffmpeg import MISSING_MESSAGE, find_ffmpeg

    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        raise RuntimeError(MISSING_MESSAGE)
    lang3 = {"en": "eng", "es": "spa", "fr": "fra", "de": "deu", "it": "ita", "pt": "por", "zh": "zho",
             "ja": "jpn", "ko": "kor", "ru": "rus", "ar": "ara", "he": "heb", "hi": "hin", "nl": "nld",
             "pl": "pol", "sv": "swe", "no": "nor", "da": "dan", "fi": "fin", "el": "ell", "tr": "tur",
             "ms": "msa", "sw": "swa"}.get(language, "und")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video), "-i", str(audio),
           "-i", str(srt), "-map", "0:v:0", "-map", "1:a:0", "-map", "2:s:0", "-c:v", "copy",
           "-c:a", "aac", "-b:a", "192k", "-c:s", "mov_text",
           "-metadata:s:a:0", f"language={lang3}", "-metadata:s:s:0", f"language={lang3}", str(out)]
    result = subprocess.run(cmd, capture_output=True, timeout=3600, check=False)
    if result.returncode != 0:
        raise RuntimeError("ffmpeg couldn't write the video: " + result.stderr.decode(errors="replace")[-300:])
