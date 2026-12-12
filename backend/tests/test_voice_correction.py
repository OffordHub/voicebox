"""Automatic voice correction and per-Persona tuning."""

import numpy as np
import pytest

from backend.services import likeness_compare, voice_tuning
from backend.tests.test_likeness import SR, db, persona, voice  # noqa: F401  (fixtures)
from backend.tests.test_likeness_compare import compare_env  # noqa: F401  (fixture)
from backend.utils import voice_correction as vc


def diffs(pitch=0.0, rate=0.0):
    return [{"key": "pitch_hz", "delta": pitch}, {"key": "speaking_rate_wps", "delta": rate}]


def test_derive_undoes_consistent_differences():
    # Qwen on a real voice: ~2 semitones low and ~31% fast across both takes.
    corr = vc.derive_correction([diffs(-1.9, 32.0), diffs(-2.0, 31.0)])
    assert corr["pitch_semitones"] == pytest.approx(1.95, abs=0.06)
    assert corr["stretch"] == pytest.approx(1 / 1.315, abs=0.01)
    assert vc.describe(corr).startswith("pitch +")
    assert vc.describe(corr).endswith("semitones, 24% slower")


def test_small_differences_are_left_alone():
    corr = vc.derive_correction([diffs(0.3, 5.0), diffs(-0.2, -4.0)])
    assert vc.is_noop(corr)
    assert vc.describe(corr) == "no correction needed"


def test_corrections_are_capped():
    corr = vc.derive_correction([diffs(-9.0, 120.0)])
    assert corr["pitch_semitones"] == vc.MAX_PITCH_SEMITONES
    assert corr["stretch"] == vc.MIN_STRETCH


def test_apply_shifts_pitch_and_timing():
    t = np.arange(SR * 3) / SR
    tone = (0.3 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)
    out = vc.apply_correction(tone, SR, {"pitch_semitones": 2.0, "stretch": 0.8})
    assert len(out) == pytest.approx(len(tone) / 0.8, rel=0.02)
    peak = np.fft.rfftfreq(len(out), 1 / SR)[np.argmax(np.abs(np.fft.rfft(out)))]
    assert peak == pytest.approx(200 * 2 ** (2 / 12), rel=0.01)
    assert vc.apply_correction(tone, SR, None) is tone


async def test_comparison_saves_corrections(compare_env, persona, db):  # noqa: F811
    # Stand-in Qwen speaks at the Persona's pitch, Chatterbox ~6.7 semitones high.
    job = likeness_compare.start_compare(persona.id, takes_per_model=2)
    for _, coro in compare_env:
        await coro
    tuning = voice_tuning.get(db, persona.id)
    assert tuning["corrections"]["chatterbox"]["pitch_semitones"] == -vc.MAX_PITCH_SEMITONES  # capped
    assert vc.is_noop(tuning["corrections"]["qwen"])
    assert job.to_dict()["corrections"]["chatterbox"]["summary"].startswith("pitch -")
    assert tuning["auto_tuned"]["engine"] == "qwen"
    db.refresh(persona)
    assert persona.default_engine is None  # manual comparison never changes the default


async def test_auto_tune_only_suggests(compare_env, persona, db):  # noqa: F811
    job = likeness_compare.maybe_auto_tune(persona.id)
    assert job is not None
    assert job.auto is True
    assert all(t.seed == likeness_compare.DEFAULT_SEEDS[0] for t in job.takes)  # one take each
    for _, coro in compare_env:
        await coro
    db.refresh(persona)
    assert persona.default_engine is None  # never switched behind the user's back
    tuning = voice_tuning.get(db, persona.id)
    assert tuning["auto_tuned"]["engine"] == "qwen"
    voice_tuning.use_suggestion(db, persona.id)
    db.refresh(persona)
    assert persona.default_engine == "qwen"
    assert not job.dir.exists()  # automatic runs clean up their audio
    # Already tuned: doesn't run again.
    assert likeness_compare.maybe_auto_tune(persona.id) is None


async def test_auto_tune_respects_users_choice(compare_env, persona, db):  # noqa: F811
    persona.default_engine = "chatterbox"
    db.commit()
    likeness_compare.maybe_auto_tune(persona.id)
    for _, coro in compare_env:
        await coro
    db.refresh(persona)
    assert persona.default_engine == "chatterbox"


def test_apply_for_profile_respects_switch(db, persona, monkeypatch):  # noqa: F811
    def fake_get_db():
        yield db

    monkeypatch.setattr(voice_tuning, "get_db", fake_get_db)
    monkeypatch.setattr(db, "close", lambda: None)
    voice_tuning.record_comparison(db, persona.id, {"qwen": [diffs(-2.0, 30.0)]})
    audio = voice(115, seconds=2)
    corrected = voice_tuning.apply_for_profile(persona.id, "qwen", audio, SR)
    assert len(corrected) > len(audio) * 1.15  # slowed down
    assert voice_tuning.apply_for_profile(persona.id, "chatterbox", audio, SR) is audio
    voice_tuning.set_auto_correct(db, persona.id, False)
    assert voice_tuning.apply_for_profile(persona.id, "qwen", audio, SR) is audio


def test_corrections_only_apply_to_the_reference_amount_they_were_measured_with(db, persona, monkeypatch):  # noqa: F811
    import json

    def fake_get_db():
        yield db

    monkeypatch.setattr(voice_tuning, "get_db", fake_get_db)
    monkeypatch.setattr(db, "close", lambda: None)
    # A correction saved before reference amounts existed (measured with "focused").
    persona.voice_tuning = json.dumps({"corrections": {"qwen": {"pitch_semitones": 2.0, "stretch": 0.8}}})
    db.commit()
    assert voice_tuning.get(db, persona.id)["reference_mode"] == "all"
    assert voice_tuning.correction_for(persona.id, "qwen") is None
    voice_tuning.set_reference_mode(db, persona.id, "focused")
    assert voice_tuning.correction_for(persona.id, "qwen") is not None


# ── character voices (variants) ─────────────────────────────────────────────


def test_character_voice_copies_samples_and_keeps_its_offset(db, persona, monkeypatch):  # noqa: F811
    from backend.database import ProfileSample, VoiceProfile

    def fake_get_db():
        yield db

    monkeypatch.setattr(voice_tuning, "get_db", fake_get_db)
    monkeypatch.setattr(db, "close", lambda: None)
    child = voice_tuning.create_variant(db, persona.id, "Grumpy Giant", pitch_semitones=-4, speed=0.85)
    parent_samples = db.query(ProfileSample).filter_by(profile_id=persona.id).count()
    child_samples = db.query(ProfileSample).filter_by(profile_id=child.id).all()
    assert len(child_samples) == parent_samples
    assert all(s.audio_path != "" and "Grumpy" not in s.audio_path for s in child_samples)
    assert db.query(VoiceProfile).filter_by(name="Grumpy Giant").one().description.startswith("Character voice")

    # The offset applies to every engine, even with automatic correction off.
    voice_tuning.set_auto_correct(db, child.id, False)
    corr = voice_tuning.correction_for(child.id, "chatterbox")
    assert corr == {"pitch_semitones": -4.0, "stretch": 0.85}
    tone = voice(200, seconds=2)
    out = voice_tuning.apply_for_profile(child.id, "chatterbox", tone, SR)
    assert len(out) > len(tone) * 1.1  # slower


def test_character_voice_adds_to_measured_correction(db, persona, monkeypatch):  # noqa: F811
    def fake_get_db():
        yield db

    monkeypatch.setattr(voice_tuning, "get_db", fake_get_db)
    monkeypatch.setattr(db, "close", lambda: None)
    voice_tuning.record_comparison(db, persona.id, {"qwen": [diffs(-2.0, 0.0)]})  # qwen +2 st fix
    child = voice_tuning.create_variant(db, persona.id, "Elf", pitch_semitones=5)
    corr = voice_tuning.correction_for(child.id, "qwen")
    assert corr["pitch_semitones"] == pytest.approx(7.0)


def test_character_voice_validation(db, persona):  # noqa: F811
    with pytest.raises(ValueError, match="name"):
        voice_tuning.create_variant(db, persona.id, "  ")
    voice_tuning.create_variant(db, persona.id, "Pirate")
    with pytest.raises(ValueError, match="already exists"):
        voice_tuning.create_variant(db, persona.id, "Pirate")
    with pytest.raises(LookupError):
        voice_tuning.create_variant(db, "missing", "X")
    clamped = voice_tuning.create_variant(db, persona.id, "Chipmunk", pitch_semitones=40, speed=9)
    data = voice_tuning.read(clamped)["variant"]
    assert data["pitch_semitones"] == 8.0
    assert data["stretch"] == 1.4


# ── delivery and ordering ───────────────────────────────────────────────────


def test_delivery_is_clamped_and_overrides_engine_defaults():
    from backend.backends.delivery import apply_delivery, clean_delivery

    assert clean_delivery({"exaggeration": 5, "cfg_weight": "0.3", "bogus": 1}) == {
        "exaggeration": 1.2, "cfg_weight": 0.3}
    mlx_defaults = {"exaggeration": 0.1, "cfg_weight": 0.5, "temperature": 0.8, "repetition_penalty": 1.2}
    params = apply_delivery(mlx_defaults, {"exaggeration": 0.65, "cfg_weight": 0.35})
    assert params == {"exaggeration": 0.65, "cfg_weight": 0.35, "temperature": 0.8, "repetition_penalty": 1.2}
    # Turbo only uses temperature; other keys are ignored rather than passed through.
    assert apply_delivery({"temperature": 0.8}, {"exaggeration": 0.9, "temperature": 0.6}) == {"temperature": 0.6}


async def test_delivery_travels_in_the_voice_prompt(db, persona, monkeypatch):  # noqa: F811
    from backend.services import profiles

    class Backend:
        async def create_voice_prompt(self, path, text, use_cache=True):
            return {"ref_audio": path, "ref_text": text}, False

        async def combine_voice_prompts(self, paths, texts):
            return np.zeros(24000, dtype=np.float32), " ".join(texts)

    monkeypatch.setattr("backend.backends.get_tts_backend_for_engine", lambda engine: Backend())
    prompt = await profiles.create_voice_prompt_for_profile(persona.id, db, use_cache=False, engine="chatterbox")
    assert "delivery" not in prompt
    voice_tuning.set_delivery(db, persona.id, {"exaggeration": 0.65, "cfg_weight": 0.35})
    prompt = await profiles.create_voice_prompt_for_profile(persona.id, db, use_cache=False, engine="chatterbox")
    assert prompt["delivery"] == {"exaggeration": 0.65, "cfg_weight": 0.35}
    voice_tuning.set_delivery(db, persona.id, None)
    prompt = await profiles.create_voice_prompt_for_profile(persona.id, db, use_cache=False, engine="chatterbox")
    assert "delivery" not in prompt


async def test_profiles_keep_the_users_order(db, persona):  # noqa: F811
    from backend.database import VoiceProfile
    from backend.services import profiles

    for name in ("Sophia", "Son"):
        db.add(VoiceProfile(name=name, language="en", voice_type="cloned"))
    db.commit()
    ids = {p.name: p.id for p in db.query(VoiceProfile).all()}
    profiles.reorder_profiles(db, [ids["Son"], ids["Ryan"], ids["Sophia"]])
    listed = [p.name for p in await profiles.list_profiles(db)]
    assert listed == ["Son", "Ryan", "Sophia"]
