"""Likeness Lab: voiceprint score + characteristics comparison for a generation."""

import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from backend import config
from backend.database import Base, Generation, ProfileSample, VoiceProfile
from backend.services import likeness, voiceprint
from backend.utils import voice_analysis

SR = 24000
RNG = np.random.default_rng(0)
TEXT = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen"
BINS = np.linspace(80, 500, 64)


def voice(f0: float, seconds: float = 8, vibrato: float = 0.06, noise: float = 0.01) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    f = f0 * (1 + vibrato * np.sin(2 * np.pi * 0.5 * t))
    phase = 2 * np.pi * np.cumsum(f) / SR
    harmonics = sum((0.3 / k) * np.sin(k * phase) for k in range(1, 8))
    gate = (np.sin(2 * np.pi * 1.25 * t) > -0.3).astype(float)
    return (harmonics * gate + noise * RNG.standard_normal(len(t))).astype(np.float32)


def fake_embed(audio, sr):
    spec = np.abs(np.fft.rfft(audio))
    freqs = np.fft.rfftfreq(len(audio), 1 / sr)
    band = (freqs > 60) & (freqs < 500)
    peak = float(freqs[band][np.argmax(spec[band])])
    v = np.exp(-((BINS - peak) ** 2) / (2 * 10.0 ** 2)) + 0.35  # finer than test_voiceprint
    return v / np.linalg.norm(v)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_data_dir", tmp_path)
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    voiceprint.set_embedder_for_tests(fake_embed)
    likeness._stats_cache.clear()
    yield session
    voiceprint.set_embedder_for_tests(None)
    session.close()


@pytest.fixture
def persona(db):
    p = VoiceProfile(name="Ryan", language="en", voice_type="cloned")
    db.add(p)
    db.commit()
    d = config.get_profiles_dir() / p.id
    d.mkdir(parents=True)
    for i, f0 in enumerate([114, 116, 115]):
        path = d / f"s{i}.wav"
        sf.write(path, voice(f0), SR)
        db.add(ProfileSample(profile_id=p.id, audio_path=config.to_storage_path(path), reference_text=TEXT))
    # A singing sample must not skew the speech comparison.
    sing = d / "sing.wav"
    sf.write(sing, voice(330, vibrato=0.2), SR)
    db.add(ProfileSample(profile_id=p.id, audio_path=config.to_storage_path(sing),
                         reference_text="la la la", style="singing"))
    db.commit()
    return p


def _generation(db, persona, audio, gid):
    path = config.get_generations_dir() / f"{gid}.wav"
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(path, audio, SR)
    g = Generation(id=gid, profile_id=persona.id, text=TEXT, language="en",
                   audio_path=config.to_storage_path(path), engine="qwen", status="completed")
    db.add(g)
    db.commit()
    return g


def test_close_clone_scores_high_and_reports_no_big_differences(db, persona):
    g = _generation(db, persona, voice(115.5), "close")
    r = likeness.generation_likeness(db, g.id)
    assert r["likeness"]["available"] is True
    assert r["likeness"]["score"] >= 85
    pitch = next(d for d in r["differences"] if d["key"] == "pitch_hz")
    assert pitch["noticeable"] is False
    assert r["real"]["pitch_hz"] == pytest.approx(115, abs=3)  # singing sample excluded


def test_higher_thinner_clone_is_described(db, persona):
    g = _generation(db, persona, voice(170, vibrato=0.01, noise=0.05), "off")
    r = likeness.generation_likeness(db, g.id)
    assert r["likeness"]["score"] < 85
    by_key = {d["key"]: d for d in r["differences"]}
    assert by_key["pitch_hz"]["direction"] == "higher"
    assert "semitone" in by_key["pitch_hz"]["summary"]
    assert by_key["pitch_variation_st"]["direction"].startswith("flatter")
    assert any("voice model" in tip for tip in r["tips"])


def test_without_voiceprint_encoder_still_reports_characteristics(db, persona, monkeypatch):
    voiceprint.set_embedder_for_tests(None)
    monkeypatch.setattr(voiceprint, "_load_encoder", lambda: None)
    g = _generation(db, persona, voice(130), "noenc")
    r = likeness.generation_likeness(db, g.id)
    # The trait comparison still gives a score without the voiceprint encoder.
    assert r["likeness"]["voiceprint_score"] is None
    assert r["likeness"]["traits_score"] is not None
    assert r["likeness"]["score"] == r["likeness"]["traits_score"]
    assert any(d["key"] == "pitch_hz" for d in r["differences"])


def test_missing_generation(db):
    with pytest.raises(LookupError):
        likeness.generation_likeness(db, "nope")


def test_analyze_measures_pitch_and_rate():
    stats = voice_analysis.analyze(voice(200), SR, TEXT)
    assert stats.pitch_hz == pytest.approx(200, rel=0.05)
    assert stats.speaking_rate_wps is not None
    assert stats.speaking_rate_wps > 1


def test_compare_wording():
    a = voice_analysis.VoiceStats(8, 5, 110, 2.0, 3.0, 1000, 0.001, 3, 0.2)
    b = voice_analysis.VoiceStats(8, 5, 125, 1.0, 3.6, 1500, 0.01, 3, 0.2)
    diffs = {d["key"]: d for d in voice_analysis.compare(a, b, "Ryan")}
    assert diffs["pitch_hz"]["summary"].startswith("The clone is 2.2 semitones higher than Ryan")
    assert diffs["speaking_rate_wps"]["summary"] == "The clone is 20% faster than Ryan."
    assert diffs["breathiness"]["summary"] == "The clone sounds much breathier than Ryan."
    assert diffs["loudness_variation_db"]["summary"] == "Close to Ryan."


def test_endpoint(db, persona):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.database import get_db
    from backend.routes import likeness as likeness_routes

    app = FastAPI()
    app.include_router(likeness_routes.router)
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    g = _generation(db, persona, voice(116), "api")
    resp = client.get(f"/history/{g.id}/likeness")
    assert resp.status_code == 200, resp.text
    assert resp.json()["profile_name"] == "Ryan"
    assert client.get("/history/missing/likeness").status_code == 404



def test_overall_score_spreads_out_close_models():
    """Two clips with near-identical voiceprint scores: the one with trait
    differences must score clearly lower overall."""
    vp = {"available": True, "score": 99, "verdict": "very close", "sample_count": 3}
    clean = [{"key": k, "delta": 0.0} for k in voice_analysis.NOTICEABLE]
    off = [{"key": "pitch_hz", "delta": -2.0}, {"key": "pitch_variation_st", "delta": -22.0},
           {"key": "speaking_rate_wps", "delta": 31.0}] + [
        {"key": k, "delta": 0.0} for k in voice_analysis.NOTICEABLE
        if k not in ("pitch_hz", "pitch_variation_st", "speaking_rate_wps")]
    a = likeness.combine_scores(vp, clean)
    b = likeness.combine_scores(vp, off)
    assert a["score"] >= 98
    assert a["score"] - b["score"] >= 12
    assert b["voiceprint_score"] == 99


def test_pause_wording():
    a = voice_analysis.VoiceStats(8, 5, 110, 2.0, 3.0, 1000, 0.001, 3, 0.30)
    b = voice_analysis.VoiceStats(8, 5, 110, 2.0, 3.0, 1000, 0.001, 3, 0.18)
    diffs = {d["key"]: d for d in voice_analysis.compare(a, b, "Ryan")}
    assert diffs["pause_ratio"]["summary"] == "The clone pauses less often than Ryan."
