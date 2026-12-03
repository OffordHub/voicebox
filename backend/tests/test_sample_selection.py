"""Which samples a Persona clones from, per requested style."""

from backend.services.sample_selection import SampleInfo, choose_samples, normalize_style


def s(sample_id, style, duration=12.0, fit=0.9, verdict="match", confirmed=False):
    return SampleInfo(id=sample_id, style=style, duration=duration, fit=fit, verdict=verdict, confirmed=confirmed)


def ids(chosen):
    return [c.id for c in chosen]


def test_requested_style_wins():
    samples = [s("n1", "natural"), s("e1", "excited"), s("c1", "calm")]
    assert ids(choose_samples(samples, "excited")) == ["e1"]


def test_natural_by_default_and_untagged_counts_as_natural():
    samples = [s("x", None), s("e1", "excited")]
    assert ids(choose_samples(samples)) == ["x"]


def test_falls_back_to_natural_when_style_missing():
    samples = [s("n1", "natural", fit=0.8), s("n2", "natural", fit=0.95), s("c1", "calm")]
    assert ids(choose_samples(samples, "excited")) == ["n2"]


def test_short_style_samples_borrow_natural():
    samples = [s("e1", "excited", duration=3.0), s("n1", "natural", duration=12.0)]
    assert ids(choose_samples(samples, "excited")) == ["e1", "n1"]


def test_stops_at_target_instead_of_using_everything():
    samples = [s(f"n{i}", "natural", duration=6.0, fit=0.9 - i * 0.01) for i in range(10)]
    chosen = choose_samples(samples, "natural")
    assert ids(chosen) == ["n0", "n1"]
    assert sum(c.duration for c in chosen) >= 10.0


def test_best_fit_first():
    samples = [s("a", "natural", fit=0.70), s("b", "natural", fit=0.95)]
    assert ids(choose_samples(samples)) == ["b"]


def test_mismatched_sample_skipped_unless_confirmed():
    samples = [s("wrong", "natural", fit=0.99, verdict="mismatch"), s("ok", "natural", fit=0.8)]
    assert ids(choose_samples(samples)) == ["ok"]
    samples[0].confirmed = True
    assert ids(choose_samples(samples)) == ["wrong"]


def test_singing_is_never_used_for_speech():
    samples = [s("sing", "singing", fit=0.99), s("talk", "calm", fit=0.5)]
    assert ids(choose_samples(samples, "singing")) == ["talk"]
    assert ids(choose_samples(samples)) == ["talk"]


def test_only_singing_still_works():
    assert ids(choose_samples([s("sing", "singing")])) == ["sing"]


def test_other_styles_only_when_nothing_else():
    samples = [s("c1", "calm")]
    assert ids(choose_samples(samples, "excited")) == ["c1"]


def test_unknown_style_treated_as_natural():
    assert normalize_style("SHOUTY") == "natural"
    assert normalize_style(" Excited ") == "excited"


def test_empty():
    assert choose_samples([]) == []


# ── create_voice_prompt_for_profile uses the selection ─────────────────────

import numpy as np  # noqa: E402
import pytest  # noqa: E402
import soundfile as sf  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from backend import config  # noqa: E402
from backend.database import Base, ProfileSample, VoiceProfile  # noqa: E402
from backend.services import profiles  # noqa: E402


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_data_dir", tmp_path)
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    from backend.services import voiceprint

    monkeypatch.setattr(voiceprint, "is_available", lambda: False)
    yield session
    session.close()


class RecordingBackend:
    def __init__(self):
        self.calls = []

    async def create_voice_prompt(self, path, text, use_cache=True):
        self.calls.append(("single", text))
        return {"ref_audio": path, "ref_text": text}, False

    async def combine_voice_prompts(self, paths, texts):
        self.calls.append(("combined", " | ".join(texts)))
        return np.zeros(24000, dtype=np.float32), " ".join(texts)


@pytest.fixture
def persona(db):
    p = VoiceProfile(name="Sophia", language="en", voice_type="cloned")
    db.add(p)
    db.commit()
    d = config.get_profiles_dir() / p.id
    d.mkdir(parents=True)
    for style, text in [(None, "natural talk"), ("excited", "so excited"), ("singing", "la la la")]:
        path = d / f"{text.replace(' ', '_')}.wav"
        sf.write(path, np.zeros(24000 * 12, dtype=np.float32), 24000)
        db.add(ProfileSample(profile_id=p.id, audio_path=config.to_storage_path(path),
                             reference_text=text, style=style))
    db.commit()
    return p


@pytest.mark.parametrize(
    ("style", "expected"),
    [(None, "natural talk"), ("excited", "so excited"), ("singing", "natural talk"), ("calm", "natural talk")],
)
async def test_voice_prompt_uses_style_matched_sample(db, persona, monkeypatch, style, expected):
    backend = RecordingBackend()
    monkeypatch.setattr("backend.backends.get_tts_backend_for_engine", lambda engine: backend)
    prompt = await profiles.create_voice_prompt_for_profile(
        persona.id, db, use_cache=False, engine="chatterbox", style=style, reference_mode="focused"
    )
    assert backend.calls == [("single", expected)]
    assert prompt["ref_text"] == expected


async def test_default_reference_uses_all_speech_samples(db, persona, monkeypatch):
    """Voicebox's original behavior (every sample glued together) is the default
    again, but singing is still left out."""
    backend = RecordingBackend()
    monkeypatch.setattr("backend.backends.get_tts_backend_for_engine", lambda engine: backend)
    await profiles.create_voice_prompt_for_profile(persona.id, db, use_cache=False, engine="qwen")
    kind, texts = backend.calls[0]
    assert kind == "combined"
    assert set(texts.split(" | ")) == {"natural talk", "so excited"}


async def test_persona_reference_mode_setting_is_used(db, persona, monkeypatch):
    from backend.services import voice_tuning

    backend = RecordingBackend()
    monkeypatch.setattr("backend.backends.get_tts_backend_for_engine", lambda engine: backend)
    voice_tuning.set_reference_mode(db, persona.id, "focused")
    await profiles.create_voice_prompt_for_profile(persona.id, db, use_cache=False, engine="qwen")
    assert backend.calls == [("single", "natural talk")]


def test_reference_modes_take_more_audio():
    samples = [s(f"n{i}", "natural", duration=12.0, fit=0.9 - i * 0.01) for i in range(6)] + [
        s("e1", "excited", duration=12.0)
    ]
    assert ids(choose_samples(samples, None, "focused")) == ["n0"]
    assert ids(choose_samples(samples, None, "extended")) == ["n0", "n1", "n2"]
    assert len(choose_samples(samples, None, "all")) == 7  # every speaking sample
    # A requested style still leads, and other styles stay out.
    excited_all = ids(choose_samples(samples, "excited", "all"))
    assert excited_all[0] == "e1"
    assert "e1" in excited_all
    assert len(excited_all) == 7


def test_all_mode_is_capped():
    samples = [s(f"n{i}", "natural", duration=20.0) for i in range(10)]
    chosen = choose_samples(samples, None, "all")
    assert sum(c.duration for c in chosen) <= 90.0 + 20.0
    assert len(chosen) < 10


def test_switched_off_samples_are_left_out():
    samples = [s("a", "natural", fit=0.99), s("b", "natural", fit=0.8)]
    samples[0].enabled = False
    assert ids(choose_samples(samples, None, "all")) == ["b"]
    samples[1].enabled = False  # all off: still clone from something
    assert len(choose_samples(samples, None, "all")) == 2


def test_odd_sample_out_is_dropped_when_enough_consistent_audio():
    good = [s(f"g{i}", "natural", duration=12.0, fit=0.95) for i in range(2)]
    odd = s("odd", "natural", duration=12.0, fit=0.7, verdict="different")
    assert "odd" not in ids(choose_samples([*good, odd], None, "all"))
    odd.confirmed = True  # the user said it's them: keep it
    assert "odd" in ids(choose_samples([*good, odd], None, "all"))


def test_odd_sample_kept_when_too_little_consistent_audio():
    good = [s("g0", "natural", duration=8.0, fit=0.95)]
    odd = s("odd", "natural", duration=12.0, fit=0.7, verdict="different")
    assert "odd" in ids(choose_samples([*good, odd], None, "all"))
