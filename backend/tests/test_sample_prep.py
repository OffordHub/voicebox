"""Voice-sample preparation: keep whole phrases, cut at pauses, transcribe what's kept."""

import base64
import io

import numpy as np
import pytest
import soundfile as sf

from backend.utils.sample_prep import (
    LEAD_PAD_S,
    TAIL_PAD_S,
    prepare_reference_sample,
)

SR = 24000
RNG = np.random.default_rng(0)


def _phrase(seconds: float) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    return (0.3 * np.sin(2 * np.pi * 180 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t))).astype(np.float32)


def _pause(seconds: float) -> np.ndarray:
    return (0.002 * RNG.standard_normal(int(SR * seconds))).astype(np.float32)


def _long_take() -> np.ndarray:
    """~40 s: starts and ends mid-word, one 2 s pause in the middle."""
    parts = [_phrase(1.0), _pause(0.4)]
    for k in range(12):
        parts += [_phrase(2.5), _pause(2.0 if k == 5 else 0.5)]
    parts.append(_phrase(1.2))
    return np.concatenate(parts)


def test_long_take_is_trimmed_to_window():
    r = prepare_reference_sample(_long_take(), SR)
    assert r.trimmed
    assert 8.0 <= r.kept_seconds <= 20.0 + LEAD_PAD_S + TAIL_PAD_S
    assert r.original_seconds > 35


def test_partial_words_at_edges_are_dropped():
    audio = _long_take()
    r = prepare_reference_sample(audio, SR)
    assert r.start_seconds > 1.0, "the mid-word opening phrase should be excluded"
    assert r.end_seconds < len(audio) / SR - 1.0, "the mid-word closing phrase should be excluded"
    assert any("starts mid-word" in n for n in r.notes)
    assert any("ends mid-word" in n for n in r.notes)


def test_output_has_silent_buffers():
    r = prepare_reference_sample(_long_take(), SR)
    lead = r.audio[: int(SR * LEAD_PAD_S)]
    tail = r.audio[-int(SR * TAIL_PAD_S):]
    assert np.abs(lead).max() == 0
    assert np.abs(tail).max() == 0


def test_cuts_land_in_pauses_not_words():
    r = prepare_reference_sample(_long_take(), SR)
    body = r.audio[int(SR * LEAD_PAD_S): -int(SR * TAIL_PAD_S)]
    edge = int(SR * 0.02)
    # The kept body starts and ends at speech onset/offset (edge silence trimmed),
    # never inside a half-cut phrase: its first and last frames carry speech energy.
    assert np.sqrt(np.mean(body[:edge] ** 2)) > 0.01
    assert np.sqrt(np.mean(body[-edge:] ** 2)) > 0.01


def test_long_inner_pause_is_shortened():
    audio = np.concatenate([_pause(0.5), _phrase(4), _pause(3.0), _phrase(5), _pause(0.5)])
    r = prepare_reference_sample(audio, SR)
    assert r.kept_seconds < 4 + 5 + 1.5 + LEAD_PAD_S + TAIL_PAD_S
    assert any("pauses were shortened" in n for n in r.notes)


def test_short_clean_take_is_kept_whole_with_note():
    audio = np.concatenate([_pause(0.5), _phrase(2), _pause(0.4), _phrase(3), _pause(0.6)])
    r = prepare_reference_sample(audio, SR)
    assert r.kept_seconds >= 5.0
    assert any("Under 8 seconds" in n for n in r.notes)


def test_silence_reports_no_speech():
    r = prepare_reference_sample(_pause(4.0), SR)
    assert any("No clear speech" in n for n in r.notes)


# ── endpoint ──────────────────────────────────────────────────────────────


@pytest.fixture
def client(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.routes import transcription

    calls = {}

    class FakeWhisper:
        async def transcribe(self, path, language, model_size):
            data, sr = sf.read(path)
            calls["seconds"] = len(data) / sr
            return " Hello from the kept part. "

    async def fake_load(model, size):
        return None

    monkeypatch.setattr(transcription, "_whisper_ready_or_202", lambda m: (FakeWhisper(), "base"))
    monkeypatch.setattr("backend.backends.load_stt_model", fake_load)

    app = FastAPI()
    app.include_router(transcription.router)
    c = TestClient(app)
    c.calls = calls
    return c


def _wav_bytes(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, audio, SR, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def test_prepare_endpoint_returns_trimmed_audio_and_transcript(client):
    resp = client.post(
        "/samples/prepare",
        files={"file": ("take.wav", _wav_bytes(_long_take()), "audio/wav")},
        data={"language": "en"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["transcript"] == "Hello from the kept part."
    assert body["transcript_status"] == "ok"
    assert body["trimmed"] is True
    audio, sr = sf.read(io.BytesIO(base64.b64decode(body["audio_base64"])))
    assert abs(len(audio) / sr - body["kept_seconds"]) < 0.05
    # Whisper heard only the kept window (as recorded, without the added
    # silent buffers), not the full take.
    window = body["end_seconds"] - body["start_seconds"]
    assert abs(client.calls["seconds"] - window) < 0.05
    assert client.calls["seconds"] < body["original_seconds"] - 10


def test_prepare_endpoint_without_transcription(client):
    resp = client.post(
        "/samples/prepare",
        files={"file": ("take.wav", _wav_bytes(_long_take()), "audio/wav")},
        data={"transcribe": "false"},
    )
    assert resp.status_code == 200
    assert resp.json()["transcript_status"] == "skipped"
    assert resp.json()["transcript"] is None


def test_prepare_endpoint_reports_whisper_downloading(client, monkeypatch):
    from fastapi import HTTPException

    from backend.routes import transcription

    def downloading(m):
        raise HTTPException(status_code=202, detail={"downloading": True})

    class NothingDownloaded:
        model_size = "base"

        def is_loaded(self):
            return False

        def _is_model_cached(self, size):
            return False

    monkeypatch.setattr(transcription, "_whisper_ready_or_202", downloading)
    monkeypatch.setattr(transcription.transcribe, "get_whisper_model", lambda: NothingDownloaded())
    resp = client.post(
        "/samples/prepare",
        files={"file": ("take.wav", _wav_bytes(_long_take()), "audio/wav")},
    )
    assert resp.status_code == 200
    assert resp.json()["transcript_status"] == "downloading"


def test_prepare_endpoint_uses_downloaded_whisper_while_turbo_downloads(client, monkeypatch):
    """Turbo still downloading must not leave the transcript empty when "base" is there."""
    from fastapi import HTTPException

    from backend.routes import transcription

    used = {}

    class OnlyBase:
        model_size = "base"

        def is_loaded(self):
            return False

        def _is_model_cached(self, size):
            return size == "base"

        async def transcribe(self, path, language, model_size):
            used["size"] = model_size
            return "Daddy, can we play dolls?"

    def downloading(m):
        raise HTTPException(status_code=202, detail={"downloading": True})

    monkeypatch.setattr(transcription, "_whisper_ready_or_202", downloading)
    monkeypatch.setattr(transcription.transcribe, "get_whisper_model", lambda: OnlyBase())
    resp = client.post(
        "/samples/prepare",
        files={"file": ("take.wav", _wav_bytes(_long_take()), "audio/wav")},
    )
    assert resp.json()["transcript_status"] == "ok"
    assert resp.json()["transcript"] == "Daddy, can we play dolls?"
    assert used["size"] == "base"


def test_prepare_endpoint_rejects_unreadable_audio(client):
    resp = client.post("/samples/prepare", files={"file": ("x.wav", b"not audio", "audio/wav")})
    assert resp.status_code == 400


def test_saving_keeps_a_trailing_buffer():
    """add_profile_sample re-runs preprocess_reference_audio; the tail must survive."""
    from backend.utils.audio import preprocess_reference_audio

    r = prepare_reference_sample(_long_take(), SR)
    saved = preprocess_reference_audio(r.audio, SR)
    tail = saved[-int(SR * 0.35):]
    assert np.abs(tail).max() < 1e-4
    assert len(saved) <= len(r.audio)


def test_transcription_audio_has_no_digital_silence_padding():
    r = prepare_reference_sample(_long_take(), SR)
    assert r.transcription_audio is not None
    # Same window, without the zero-filled buffers added to the saved audio.
    assert np.abs(r.transcription_audio[: int(SR * 0.1)]).max() > 0
    assert np.abs(r.transcription_audio[-int(SR * 0.1):]).max() > 0
    assert abs(len(r.transcription_audio) / SR - (r.end_seconds - r.start_seconds)) < 0.05


def test_prepare_endpoint_strips_whisper_loops(client, monkeypatch):
    from backend.routes import transcription

    class LoopingWhisper:
        async def transcribe(self, path, language, model_size):
            return "Daddy, can we play dolls?" + " airplane" * 30

    monkeypatch.setattr(transcription, "_whisper_ready_or_202", lambda m: (LoopingWhisper(), "turbo"))
    resp = client.post(
        "/samples/prepare",
        files={"file": ("take.wav", _wav_bytes(_long_take()), "audio/wav")},
    )
    assert resp.status_code == 200
    assert resp.json()["transcript"] == "Daddy, can we play dolls?"


def test_prepare_endpoint_prefers_dictation_whisper_model(client, monkeypatch):
    from backend.routes import transcription

    seen = {}

    class Whisper:
        async def transcribe(self, path, language, model_size):
            return "ok"

    def ready(m):
        seen["model"] = m
        return Whisper(), m or "base"

    monkeypatch.setattr(transcription, "_preferred_stt_model", lambda: "turbo")
    monkeypatch.setattr(transcription, "_whisper_ready_or_202", ready)
    client.post("/samples/prepare", files={"file": ("t.wav", _wav_bytes(_long_take()), "audio/wav")})
    assert seen["model"] == "turbo"


def test_continuous_speech_without_pauses_is_still_trimmed():
    """A child talking non-stop for 45 s has no real pauses; the clip must still fit."""
    t = np.arange(int(SR * 45)) / SR
    talk = (0.3 * np.sin(2 * np.pi * 220 * t) * (0.7 + 0.3 * np.sin(2 * np.pi * 3 * t))).astype(np.float32)
    r = prepare_reference_sample(talk, SR)
    assert r.kept_seconds <= 20.0 + LEAD_PAD_S + TAIL_PAD_S
    assert not any("No clear speech" in n for n in r.notes)


def test_noisy_room_speech_is_detected_and_trimmed():
    t = np.arange(int(SR * 45)) / SR
    talk = 0.3 * np.sin(2 * np.pi * 220 * t) * (0.5 + 0.5 * (np.sin(2 * np.pi * 0.7 * t) > 0))
    noisy = (talk + 0.08 * RNG.standard_normal(len(t))).astype(np.float32)
    r = prepare_reference_sample(noisy, SR)
    assert r.kept_seconds <= 20.0 + LEAD_PAD_S + TAIL_PAD_S
    assert not any("No clear speech" in n for n in r.notes)


@pytest.mark.parametrize("seed", range(8))
def test_output_never_exceeds_maximum(seed):
    rng = np.random.default_rng(seed)
    parts, total = [], 0.0
    while total < 45:
        w = rng.uniform(0.1, 3.0)
        g = rng.choice([0.0, 0.03, 0.1, 0.3, 1.0])
        tt = np.arange(int(SR * w)) / SR
        parts += [0.3 * np.sin(2 * np.pi * rng.uniform(120, 300) * tt),
                  rng.uniform(0, 0.05) * rng.standard_normal(int(SR * g))]
        total += w + g
    r = prepare_reference_sample(np.concatenate(parts).astype(np.float32), SR)
    assert r.kept_seconds <= 20.0 + LEAD_PAD_S + TAIL_PAD_S + 0.05


def test_no_speech_is_capped_too():
    r = prepare_reference_sample((0.0005 * RNG.standard_normal(SR * 45)).astype(np.float32), SR)
    assert r.kept_seconds <= 20.0
    assert any("No clear speech" in n for n in r.notes)


def test_keep_natural_keeps_more_audio_and_pauses():
    audio = np.concatenate([_pause(0.5), _phrase(4), _pause(2.0), _phrase(6), _pause(0.5),
                            _phrase(8), _pause(0.6), _phrase(5), _pause(0.5)])
    tight = prepare_reference_sample(audio, SR)
    natural = prepare_reference_sample(audio, SR, keep_natural=True)
    assert natural.kept_seconds > tight.kept_seconds
    assert natural.kept_seconds <= 29.0 + LEAD_PAD_S + TAIL_PAD_S
    assert not any("pauses were shortened" in n for n in natural.notes)


def test_keep_natural_still_fits_profile_limit():
    r = prepare_reference_sample(_long_take(), SR, keep_natural=True)
    assert r.kept_seconds <= 29.0 + LEAD_PAD_S + TAIL_PAD_S
    assert r.start_seconds > 1.0  # mid-word opening still dropped
