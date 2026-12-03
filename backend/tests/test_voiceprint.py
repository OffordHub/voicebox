"""Voiceprint checks: does a new sample sound like the profile it's added to?

The real encoder (Chatterbox's voice encoder) needs model weights, so these
tests swap in a stand-in embedder: each synthetic "speaker" is a tone at a
characteristic pitch, and the stand-in embeds a clip by where its energy sits
in the spectrum. Same pitch → same direction; different pitch → different.
"""

import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from backend import config
from backend.database import Base, ProfileSample, VoiceProfile
from backend.services import voiceprint

SR = 16000
BINS = np.linspace(80, 500, 64)


def _speaker_clip(pitch: float, seconds: float = 3.0, seed: int = 0, wobble: float = 0.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.arange(int(SR * seconds)) / SR
    f = pitch * (1 + wobble * rng.uniform(-1, 1))
    return (0.3 * np.sin(2 * np.pi * f * t) + 0.01 * rng.standard_normal(len(t))).astype(np.float32)


def _fake_embed(audio: np.ndarray, sr: int) -> np.ndarray:
    spec = np.abs(np.fft.rfft(audio))
    freqs = np.fft.rfftfreq(len(audio), 1 / sr)
    peak = float(freqs[np.argmax(spec)])
    vec = np.exp(-((BINS - peak) ** 2) / (2 * 40.0 ** 2)) + 0.35  # shared floor, like real embeddings
    return vec / np.linalg.norm(vec)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_data_dir", tmp_path)
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    voiceprint.set_embedder_for_tests(_fake_embed)
    yield session
    voiceprint.set_embedder_for_tests(None)
    session.close()


def _profile(db, name: str, pitch: float, n: int, wobble: float = 0.0) -> VoiceProfile:
    p = VoiceProfile(name=name, language="en", voice_type="cloned")
    db.add(p)
    db.commit()
    d = config.get_profiles_dir() / p.id
    d.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        path = d / f"s{i}.wav"
        sf.write(path, _speaker_clip(pitch, seed=i, wobble=wobble), SR)
        db.add(ProfileSample(profile_id=p.id, audio_path=config.to_storage_path(path),
                             reference_text="hello"))
    db.commit()
    return p


def _vec(pitch: float, seed: int = 99) -> np.ndarray:
    return voiceprint.embed_audio(_speaker_clip(pitch, seed=seed), SR)


def test_same_speaker_matches(db):
    dad = _profile(db, "Ryan", pitch=120, n=4)
    r = voiceprint.check_against_profiles(db, _vec(121), dad.id)
    assert r["profile"]["verdict"] == "match"
    assert r["suggestion"] is None


def test_other_speaker_is_flagged_and_right_profile_suggested(db):
    dad = _profile(db, "Ryan", pitch=120, n=4)
    _profile(db, "Sophia", pitch=300, n=4)
    r = voiceprint.check_against_profiles(db, _vec(302), dad.id)
    assert r["profile"]["verdict"] == "mismatch"
    assert r["suggestion"]["name"] == "Sophia"
    assert r["suggestion"]["verdict"] == "match"


def test_no_suggestion_when_nothing_else_matches(db):
    dad = _profile(db, "Ryan", pitch=120, n=4)
    r = voiceprint.check_against_profiles(db, _vec(420), dad.id)
    assert r["profile"]["verdict"] == "mismatch"
    assert r["suggestion"] is None


def test_new_profile_without_samples(db):
    p = VoiceProfile(name="Empty", language="en", voice_type="cloned")
    db.add(p)
    db.commit()
    _profile(db, "Sophia", pitch=300, n=3)
    r = voiceprint.check_against_profiles(db, _vec(301), p.id)
    assert r["profile"]["verdict"] == "new"
    # Creating "Empty" from Sophia's voice → suggest Sophia.
    assert r["suggestion"]["name"] == "Sophia"


def test_variable_voice_gets_wider_tolerance(db):
    steady = _profile(db, "Adult", pitch=150, n=5, wobble=0.0)
    varied = _profile(db, "Child", pitch=280, n=5, wobble=0.35)
    steady_th = voiceprint.thresholds_for([v for _, v in voiceprint.sample_voiceprints(db, steady.id)])
    varied_th = voiceprint.thresholds_for([v for _, v in voiceprint.sample_voiceprints(db, varied.id)])
    assert varied_th.mismatch <= steady_th.mismatch
    assert varied_th.mismatch >= voiceprint.MIN_MISMATCH_SIMILARITY


def test_single_sample_is_gentler(db):
    p = _profile(db, "One", pitch=150, n=1)
    th = voiceprint.thresholds_for([v for _, v in voiceprint.sample_voiceprints(db, p.id)])
    assert th.confidence == "low"
    assert th.mismatch < voiceprint.MISMATCH_SIMILARITY


def test_voiceprints_are_backfilled_and_stored(db):
    p = _profile(db, "Ryan", pitch=120, n=3)
    assert all(s.voiceprint is None for s in db.query(ProfileSample).all())
    voiceprint.sample_voiceprints(db, p.id)
    stored = db.query(ProfileSample).filter_by(profile_id=p.id).all()
    assert all(s.voiceprint and s.voiceprint_model == voiceprint.MODEL_ID for s in stored)


def test_consistency_flags_the_odd_sample_out(db):
    p = _profile(db, "Ryan", pitch=120, n=4)
    d = config.get_profiles_dir() / p.id
    odd = d / "odd.wav"
    sf.write(odd, _speaker_clip(320, seed=7), SR)
    s = ProfileSample(profile_id=p.id, audio_path=config.to_storage_path(odd), reference_text="hi")
    db.add(s)
    db.commit()
    result = voiceprint.sample_consistency(db, p.id)
    by_id = {row["sample_id"]: row for row in result["samples"]}
    assert by_id[s.id]["verdict"] == "mismatch"
    others = [row for sid, row in by_id.items() if sid != s.id]
    assert all(row["verdict"] in ("match", "different") for row in others)


def test_unavailable_encoder_never_blocks(db, monkeypatch):
    voiceprint.set_embedder_for_tests(None)
    monkeypatch.setattr(voiceprint, "_load_encoder", lambda: None)
    assert voiceprint.is_available() is False
    assert voiceprint.embed_audio(_speaker_clip(120), SR) is None


# ── HTTP ──────────────────────────────────────────────────────────────────


@pytest.fixture
def client(db):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.database import get_db
    from backend.routes import profiles as profile_routes

    app = FastAPI()
    app.include_router(profile_routes.router)
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def _wav_bytes(audio: np.ndarray) -> bytes:
    import io

    buf = io.BytesIO()
    sf.write(buf, audio, SR, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def test_check_endpoint(client, db):
    dad = _profile(db, "Ryan", pitch=120, n=4)
    _profile(db, "Sophia", pitch=300, n=4)
    resp = client.post(
        "/voiceprint/check",
        files={"file": ("s.wav", _wav_bytes(_speaker_clip(300, seed=42)), "audio/wav")},
        data={"profile_id": dad.id},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["available"] is True
    assert body["profile"]["verdict"] == "mismatch"
    assert body["suggestion"]["name"] == "Sophia"


def test_consistency_endpoint(client, db):
    p = _profile(db, "Ryan", pitch=120, n=3)
    resp = client.get(f"/profiles/{p.id}/samples/consistency")
    assert resp.status_code == 200
    assert len(resp.json()["samples"]) == 3


def test_add_sample_stores_voiceprint_and_confirmation(client, db):
    p = _profile(db, "Ryan", pitch=120, n=2)
    long_clip = np.concatenate([_speaker_clip(120, seconds=4, seed=5)])
    resp = client.post(
        f"/profiles/{p.id}/samples",
        files={"file": ("s.wav", _wav_bytes(long_clip), "audio/wav")},
        data={"reference_text": "hello there", "confirmed_by_user": "true"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["confirmed_by_user"] is True
    row = db.query(ProfileSample).filter_by(id=resp.json()["id"]).one()
    assert row.voiceprint
    assert row.voiceprint_model == voiceprint.MODEL_ID


def test_confirmed_variants_do_not_let_strangers_in(db):
    """A Persona with two distinct voices (e.g. a child's normal and silly voice)
    must still reject a third, unrelated voice."""
    p = _profile(db, "Sophia", pitch=280, n=3)
    d = config.get_profiles_dir() / p.id
    for i in range(2):  # confirmed "silly voice" samples
        path = d / f"silly{i}.wav"
        sf.write(path, _speaker_clip(140, seed=20 + i), SR)
        db.add(ProfileSample(profile_id=p.id, audio_path=config.to_storage_path(path),
                             reference_text="silly", confirmed_by_user=True))
    db.commit()
    assert voiceprint.check_against_profiles(db, _vec(142), p.id)["profile"]["verdict"] == "match"
    assert voiceprint.check_against_profiles(db, _vec(282), p.id)["profile"]["verdict"] == "match"
    assert voiceprint.check_against_profiles(db, _vec(450), p.id)["profile"]["verdict"] == "mismatch"


def test_better_match_suggested_even_when_target_only_says_different(db, monkeypatch):
    """A parent's clip added to a child's Persona: the child's check may only say
    "different", but the parent's Persona fits clearly better and must be offered."""
    sophia = _profile(db, "Sophia", pitch=300, n=4)
    ryan = _profile(db, "Ryan", pitch=120, n=4)
    # Force the bands so the child's rating lands in "different".
    monkeypatch.setattr(voiceprint, "thresholds_for", lambda vectors: voiceprint.Thresholds(0.99, 0.2, "high"))
    r = voiceprint.check_against_profiles(db, _vec(124), sophia.id)
    assert r["profile"]["verdict"] == "different"
    assert r["suggestion"]["profile_id"] == ryan.id


def test_no_suggestion_when_target_fits_best(db):
    sophia = _profile(db, "Sophia", pitch=300, n=4)
    _profile(db, "Ryan", pitch=120, n=4)
    r = voiceprint.check_against_profiles(db, _vec(298), sophia.id)
    assert r["suggestion"] is None


def test_real_family_calibration():
    """Measured on a real family: father vs. his own Persona 0.94, vs. his daughter's 0.66."""
    single = voiceprint.Thresholds(
        voiceprint.MATCH_SIMILARITY - voiceprint.SINGLE_SAMPLE_SLACK,
        voiceprint.MISMATCH_SIMILARITY - voiceprint.SINGLE_SAMPLE_SLACK,
        "low",
    )
    assert voiceprint.verdict(0.94, single) == "match"
    assert voiceprint.verdict(0.66, single) == "mismatch"
    # However varied a Persona's own samples are, a family member's 0.66 is never a match.
    assert voiceprint.MIN_MISMATCH_SIMILARITY <= 0.66 < voiceprint.MATCH_SIMILARITY


def test_new_persona_not_matched_to_a_varied_child_on_a_loose_fit(db, monkeypatch):
    """A child Persona with a wide tolerance must not swallow another child's
    first sample: suggesting an existing Persona needs a strong match."""
    sophia = _profile(db, "Sophia", pitch=300, n=4)
    son = VoiceProfile(name="Son", language="en", voice_type="cloned")
    db.add(son)
    db.commit()
    # Sophia's adaptive bands are very wide (her many voices)...
    monkeypatch.setattr(voiceprint, "thresholds_for", lambda vectors: voiceprint.Thresholds(0.5, 0.3, "high"))
    vec = _vec(240)  # ...and the son's clip is only a loose fit to her.
    sim = voiceprint.similarity(vec, voiceprint.sample_voiceprints(db, sophia.id)[0][1])
    assert sim < voiceprint.SUGGEST_SIMILARITY
    r = voiceprint.check_against_profiles(db, vec, son.id)
    assert r["suggestion"] is None


def test_fit_scores_point_out_the_odd_sample(db):
    p = _profile(db, "Ryan", pitch=120, n=4)
    d = config.get_profiles_dir() / p.id
    path = d / "too_close.wav"
    sf.write(path, _speaker_clip(175, seed=9), SR)  # a sample that sounds off
    s = ProfileSample(profile_id=p.id, audio_path=config.to_storage_path(path), reference_text="hi")
    db.add(s)
    db.commit()
    rows = {r["sample_id"]: r for r in voiceprint.sample_consistency(db, p.id)["samples"]}
    assert rows[s.id]["least_like_others"] is True
    assert all(r["fit"] > rows[s.id]["fit"] for sid, r in rows.items() if sid != s.id)
    assert sum(1 for r in rows.values() if r.get("least_like_others")) == 1


def test_no_odd_one_out_when_samples_agree(db):
    p = _profile(db, "Ryan", pitch=120, n=4)
    rows = voiceprint.sample_consistency(db, p.id)["samples"]
    assert not any(r.get("least_like_others") for r in rows)
