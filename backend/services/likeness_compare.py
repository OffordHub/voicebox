"""Likeness Lab auto-compare: which voice model sounds most like this Persona?

One test sentence is generated with every downloaded voice-cloning model,
a couple of takes each (different seeds), and every take gets the likeness
score and characteristics comparison from services/likeness.py. The ranked
results let the user listen to the best few and make the winner the
Persona's default engine.

Takes never touch the generations table or the history list: audio goes to a
scratch folder under the data directory and is deleted with the job. Each
take runs through the normal generation queue, so a comparison never
competes with the user's own generations for the GPU.
"""

from __future__ import annotations

import logging
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .. import config
from ..database import VoiceProfile as DBVoiceProfile, get_db

logger = logging.getLogger(__name__)

DEFAULT_TEXT = (
    "Hey, it's me. I just wanted to tell you about my day. We went to the park, "
    "grabbed some lunch, and honestly, it was one of the best afternoons we've had in a while."
)
DEFAULT_SEEDS = (11, 42)
MAX_TAKES = 3
JOB_TTL_SECONDS = 6 * 3600


@dataclass
class Take:
    index: int
    engine: str
    model_size: str
    label: str
    seed: int
    status: str = "queued"          # queued | generating | done | failed | cancelled
    score: int | None = None
    verdict: str | None = None
    similarity: float | None = None
    noticeable: list[str] = field(default_factory=list)  # plain-language differences
    error: str | None = None


@dataclass
class CompareJob:
    id: str
    profile_id: str
    profile_name: str
    text: str
    style: str | None
    created: float
    takes: list[Take]

    @property
    def dir(self) -> Path:
        return config.get_data_dir() / "cache" / "likeness_compare" / self.id

    def audio_path(self, index: int) -> Path:
        return self.dir / f"{index}.wav"

    def to_dict(self) -> dict:
        done = [t for t in self.takes if t.status == "done" and t.score is not None]
        ranking = [t.index for t in sorted(done, key=lambda t: t.score, reverse=True)]
        finished = all(t.status in ("done", "failed", "cancelled") for t in self.takes)
        return {
            "id": self.id,
            "profile_id": self.profile_id,
            "profile_name": self.profile_name,
            "text": self.text,
            "style": self.style,
            "finished": finished,
            "takes": [asdict(t) for t in self.takes],
            "ranking": ranking,
        }


_jobs: dict[str, CompareJob] = {}


def available_models() -> list[dict]:
    """Voice-cloning models, and whether each is downloaded on this machine."""
    from ..backends import get_tts_backend_for_engine, get_tts_model_configs
    from .profiles import CLONING_ENGINES

    out = []
    for cfg in get_tts_model_configs():
        if cfg.engine not in CLONING_ENGINES:
            continue
        try:
            backend = get_tts_backend_for_engine(cfg.engine)
            if cfg.engine in ("qwen", "qwen_custom_voice", "tada"):
                cached = bool(backend._is_model_cached(cfg.model_size))
            else:
                cached = bool(backend._is_model_cached())
        except Exception:
            logger.debug("Cache check failed for %s", cfg.engine, exc_info=True)
            cached = False
        out.append({
            "key": f"{cfg.engine}:{cfg.model_size}",
            "engine": cfg.engine,
            "model_size": cfg.model_size,
            "label": cfg.display_name,
            "downloaded": cached,
        })
    return out


def _cleanup_old_jobs() -> None:
    now = time.time()
    for job_id in [j for j, job in _jobs.items() if now - job.created > JOB_TTL_SECONDS]:
        delete_job(job_id)


def start_compare(
    profile_id: str,
    text: str | None = None,
    style: str | None = None,
    models: list[str] | None = None,
    takes_per_model: int = 2,
) -> CompareJob:
    """Queue a comparison. *models* are "engine:model_size" keys; default is
    every downloaded voice-cloning model."""
    from .task_queue import enqueue_generation

    _cleanup_old_jobs()
    db = next(get_db())
    try:
        profile = db.query(DBVoiceProfile).filter_by(id=profile_id).first()
        if profile is None:
            raise LookupError("Profile not found")
        if (profile.voice_type or "cloned") != "cloned":
            raise ValueError("Auto-compare works with cloned voices (made from recordings)")
        name = profile.name
    finally:
        db.close()

    available = {m["key"]: m for m in available_models()}
    keys = models or [k for k, m in available.items() if m["downloaded"]]
    chosen = [available[k] for k in keys if k in available and available[k]["downloaded"]]
    if not chosen:
        raise ValueError("No voice models are downloaded yet. Download one on the Models page first.")

    seeds = DEFAULT_SEEDS + tuple(range(100, 100 + MAX_TAKES))
    takes_per_model = max(1, min(MAX_TAKES, takes_per_model))
    job = CompareJob(
        id=uuid.uuid4().hex[:12],
        profile_id=profile_id,
        profile_name=name,
        text=(text or DEFAULT_TEXT).strip(),
        style=style,
        created=time.time(),
        takes=[],
    )
    for m in chosen:
        for seed in seeds[:takes_per_model]:
            job.takes.append(Take(index=len(job.takes), engine=m["engine"], model_size=m["model_size"],
                                  label=m["label"], seed=seed))
    job.dir.mkdir(parents=True, exist_ok=True)
    _jobs[job.id] = job
    for take in job.takes:
        enqueue_generation(_queue_id(job, take), _run_take(job, take))
    return job


def _queue_id(job: CompareJob, take: Take) -> str:
    return f"likeness-{job.id}-{take.index}"


async def _run_take(job: CompareJob, take: Take) -> None:
    from ..utils.audio import load_audio
    from . import likeness
    from .generation import generate_audio_sync

    if take.status == "cancelled":
        return
    take.status = "generating"
    try:
        wav = await generate_audio_sync(
            profile_id=job.profile_id,
            text=job.text,
            language="en",
            engine=take.engine,
            model_size=take.model_size,
            seed=take.seed,
            style=job.style,
        )
        path = job.audio_path(take.index)
        path.write_bytes(wav)
        audio, sr = load_audio(str(path), sample_rate=16000)
        db = next(get_db())
        try:
            result = likeness.score_audio(db, job.profile_id, audio, sr, job.text, job.profile_name)
        finally:
            db.close()
        take.score = result["likeness"].get("score")
        take.verdict = result["likeness"].get("verdict")
        take.similarity = result["likeness"].get("similarity")
        take.noticeable = [d["summary"] for d in result["differences"] if d["noticeable"]]
        take.status = "done"
    except Exception as e:  # one engine failing must not sink the comparison
        logger.exception("Likeness compare take %s failed", take.index)
        take.status = "failed"
        take.error = str(e)[:300]


def get_job(job_id: str) -> CompareJob | None:
    return _jobs.get(job_id)


def delete_job(job_id: str) -> bool:
    from .task_queue import cancel_generation

    job = _jobs.pop(job_id, None)
    if job is None:
        return False
    for take in job.takes:
        if take.status in ("queued", "generating"):
            cancel_generation(_queue_id(job, take))
            take.status = "cancelled"
    shutil.rmtree(job.dir, ignore_errors=True)
    return True


def apply_winner(job_id: str, index: int) -> dict:
    """Make the chosen take's engine the Persona's default engine."""
    from .profiles import validate_profile_engine

    job = _jobs.get(job_id)
    if job is None:
        raise LookupError("Comparison not found")
    if not 0 <= index < len(job.takes):
        raise LookupError("Take not found")
    take = job.takes[index]
    db = next(get_db())
    try:
        profile = db.query(DBVoiceProfile).filter_by(id=job.profile_id).first()
        if profile is None:
            raise LookupError("Profile not found")
        validate_profile_engine(profile, take.engine)
        profile.default_engine = take.engine
        db.commit()
        return {"profile_id": profile.id, "default_engine": take.engine, "model_size": take.model_size}
    finally:
        db.close()
