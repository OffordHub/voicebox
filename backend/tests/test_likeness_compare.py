"""Likeness Lab auto-compare: rank voice models by how much they sound like the Persona."""

import io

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


async def test_compares_reference_amounts_and_applies_the_winner(compare_env, persona, db, monkeypatch):  # noqa: F811
    """Models x reference amounts: here "all samples" sounds right and "focused"
    drifts high, so Qwen + all wins, and "Use this" saves both choices."""
    import backend.services.generation as generation
    from backend.services import voice_tuning

    original = generation.generate_audio_sync

    async def by_mode(*, reference_mode=None, **kwargs):
        if reference_mode == "focused":
            kwargs["engine"] = "chatterbox"  # the fake's off-pitch voice: sounds clearly off
        return await original(**kwargs)

    monkeypatch.setattr(generation, "generate_audio_sync", by_mode)
    job = likeness_compare.start_compare(
        persona.id, takes_per_model=1, models=["qwen:1.7B"], reference_modes=["all", "focused"]
    )
    assert [t.reference_mode for t in job.takes] == ["all", "focused"]
    await _run_all(compare_env)
    ranking = job.to_dict()["ranking"]
    best, worst = job.takes[ranking[0]], job.takes[ranking[-1]]
    assert best.reference_mode == "all"
    assert worst.reference_mode == "focused"
    assert best.score > worst.score
    out = likeness_compare.apply_winner(job.id, best.index)
    assert out["reference_mode"] == "all"
    assert voice_tuning.get(db, persona.id)["reference_mode"] == "all"


async def test_benchmark_clip_is_scored_alongside(compare_env, persona, db):  # noqa: F811
    from backend.database import Generation

    path = config.get_generations_dir() / "earlier.wav"
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(path, voice(115), SR)
    db.add(Generation(id="earlier", profile_id=persona.id, text="An earlier clip of me talking.",
                      language="en", audio_path=config.to_storage_path(path), engine="qwen",
                      status="completed"))
    db.commit()
    job = likeness_compare.start_compare(persona.id, takes_per_model=1, models=["qwen:1.7B"],
                                         benchmark_generation_id="earlier")
    bench = [t for t in job.takes if t.is_benchmark]
    assert len(bench) == 1
    await _run_all(compare_env)
    assert bench[0].status == "done"
    assert bench[0].score is not None
    assert job.audio_path(bench[0].index).exists()
    with pytest.raises(ValueError, match="benchmark"):
        likeness_compare.apply_winner(job.id, bench[0].index)


def test_benchmark_must_belong_to_the_persona(compare_env, persona):  # noqa: F811
    with pytest.raises(ValueError, match="benchmark"):
        likeness_compare.start_compare(persona.id, benchmark_generation_id="missing")
