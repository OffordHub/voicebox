"""Likeness Lab auto-compare: rank voice models by how much they sound like the Persona."""

import io

import numpy as np
import pytest
import soundfile as sf

from backend import config
from backend.services import likeness_compare
from backend.tests.test_likeness import SR, db, fake_embed, persona, voice  # noqa: F401  (fixtures)

PITCH_BY_ENGINE = {"qwen": 115.0, "chatterbox": 165.0, "luxtts": 140.0}


@pytest.fixture
def compare_env(db, persona, monkeypatch):  # noqa: F811
    queued = []
    monkeypatch.setattr("backend.services.task_queue.enqueue_generation",
                        lambda gid, coro: queued.append((gid, coro)))
    monkeypatch.setattr("backend.services.task_queue.cancel_generation", lambda gid: "queued")

    def fake_get_db():
        yield db

    monkeypatch.setattr(likeness_compare, "get_db", fake_get_db)
    monkeypatch.setattr(db, "close", lambda: None)
    monkeypatch.setattr(likeness_compare, "available_models", lambda: [
        {"key": "qwen:1.7B", "engine": "qwen", "model_size": "1.7B", "label": "Qwen3-TTS 1.7B", "downloaded": True},
        {"key": "chatterbox:default", "engine": "chatterbox", "model_size": "default",
         "label": "Chatterbox", "downloaded": True},
        {"key": "tada:1B", "engine": "tada", "model_size": "1B", "label": "TADA 1B", "downloaded": False},
    ])

    async def fake_generate(*, engine, seed, text, **kwargs):
        if engine == "luxtts":
            raise RuntimeError("engine exploded")
        # Speak at the Persona's pace (15 words in 8 s) so only pitch differs.
        seconds = len(text.split()) * 8 / 15
        audio = voice(PITCH_BY_ENGINE[engine] + (seed % 3), seconds=seconds)
        buf = io.BytesIO()
        sf.write(buf, audio, SR, format="WAV")
        return buf.getvalue()

    monkeypatch.setattr("backend.services.generation.generate_audio_sync", fake_generate)
    likeness_compare._jobs.clear()
    return queued


async def _run_all(queued):
    for _, coro in queued:
        await coro


async def test_compare_ranks_closest_model_first(compare_env, persona):  # noqa: F811
    job = likeness_compare.start_compare(persona.id, takes_per_model=2)
    assert len(job.takes) == 4  # 2 downloaded models x 2 takes; TADA isn't downloaded
    assert {t.engine for t in job.takes} == {"qwen", "chatterbox"}
    await _run_all(compare_env)

    result = job.to_dict()
    assert result["finished"] is True
    best = job.takes[result["ranking"][0]]
    worst = job.takes[result["ranking"][-1]]
    assert best.engine == "qwen"
    assert worst.engine == "chatterbox"
    assert best.score > worst.score
    assert any("higher" in s for s in worst.noticeable)
    assert job.audio_path(best.index).exists()


async def test_failed_engine_does_not_sink_comparison(compare_env, persona, monkeypatch):  # noqa: F811
    monkeypatch.setattr(likeness_compare, "available_models", lambda: [
        {"key": "qwen:1.7B", "engine": "qwen", "model_size": "1.7B", "label": "Qwen", "downloaded": True},
        {"key": "luxtts:default", "engine": "luxtts", "model_size": "default", "label": "LuxTTS", "downloaded": True},
    ])
    job = likeness_compare.start_compare(persona.id, takes_per_model=1)
    await _run_all(compare_env)
    by_engine = {t.engine: t for t in job.takes}
    assert by_engine["luxtts"].status == "failed"
    assert "exploded" in by_engine["luxtts"].error
    assert by_engine["qwen"].status == "done"
    assert job.to_dict()["finished"] is True


async def test_apply_winner_sets_default_engine(compare_env, persona, db):  # noqa: F811
    job = likeness_compare.start_compare(persona.id, takes_per_model=1)
    await _run_all(compare_env)
    winner = job.to_dict()["ranking"][0]
    out = likeness_compare.apply_winner(job.id, winner)
    assert out["default_engine"] == "qwen"
    db.refresh(persona)
    assert persona.default_engine == "qwen"


async def test_delete_job_removes_audio(compare_env, persona):  # noqa: F811
    job = likeness_compare.start_compare(persona.id, takes_per_model=1)
    await _run_all(compare_env)
    assert job.dir.exists()
    assert likeness_compare.delete_job(job.id) is True
    assert not job.dir.exists()
    assert likeness_compare.get_job(job.id) is None


def test_requires_a_downloaded_model(compare_env, persona, monkeypatch):  # noqa: F811
    monkeypatch.setattr(likeness_compare, "available_models", lambda: [
        {"key": "tada:1B", "engine": "tada", "model_size": "1B", "label": "TADA", "downloaded": False},
    ])
    with pytest.raises(ValueError, match="No voice models are downloaded"):
        likeness_compare.start_compare(persona.id)


def test_unknown_profile(compare_env):
    with pytest.raises(LookupError):
        likeness_compare.start_compare("missing")


def test_takes_never_touch_history(compare_env, persona, db):  # noqa: F811
    from backend.database import Generation

    likeness_compare.start_compare(persona.id, takes_per_model=1)
    assert db.query(Generation).count() == 0
    assert str(config.get_data_dir()) in str(next(iter(likeness_compare._jobs.values())).dir)
