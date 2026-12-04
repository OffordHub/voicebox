"""Translate / Dub pipeline with fake Whisper, LLM and TTS."""

import io
import json
import shutil
import subprocess
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from backend import config
from backend.services import dubbing

SR = dubbing.SR


def tone(freq, seconds, amp=0.3):
    t = np.arange(int(seconds * SR)) / SR
    return (amp * np.sin(2 * np.pi * freq * t) * (1 + 0.3 * np.sin(2 * np.pi * 3 * t))).astype(np.float32)


def silence(seconds):
    return np.zeros(int(seconds * SR), dtype=np.float32)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "get_data_dir", lambda: tmp_path)
    # Two "speakers": a low voice then a high voice then the low one again.
    audio = np.concatenate([silence(0.5), tone(120, 2.0), silence(0.8), tone(240, 1.5),
                            silence(0.8), tone(120, 1.2), silence(0.5)])
    src = tmp_path / "upload.wav"
    sf.write(src, audio, SR)

    class FakeWhisper:
        calls = 0

        async def transcribe(self, path, language=None, size=None):
            FakeWhisper.calls += 1
            return f"line {FakeWhisper.calls}"

    async def fake_whisper():
        return FakeWhisper(), "turbo"

    monkeypatch.setattr(dubbing, "_whisper", fake_whisper)

    # Voiceprint stand-in: pitch decides the "voice".
    monkeypatch.setattr("backend.services.voiceprint.is_available", lambda: True)

    def fake_embed(clip, sr):
        spec = np.abs(np.fft.rfft(clip))
        peak = np.argmax(spec) * sr / len(clip)
        return np.array([1.0, 0.0]) if peak < 180 else np.array([0.0, 1.0])

    monkeypatch.setattr("backend.services.voiceprint.embed_audio", fake_embed)

    class FakeLLM:
        prompts: list = []  # noqa: RUF012

        async def generate(self, prompt, system=None, max_tokens=0, temperature=0, model_size=None, **kw):
            FakeLLM.prompts.append((system, prompt))
            lines = [ln.split(". ", 1)[1] for ln in prompt.splitlines()]
            return "<think>hmm</think>" + json.dumps([f"línea {ln.split()[-1]}" for ln in lines])

    async def fake_load(backend, size):
        return None

    monkeypatch.setattr("backend.services.llm.get_llm_model", lambda: FakeLLM())
    monkeypatch.setattr("backend.services.llm.resolve_model_size", lambda b, r: "4B")
    monkeypatch.setattr("backend.backends.load_llm_model", fake_load)

    queued = []
    monkeypatch.setattr("backend.services.task_queue.enqueue_generation",
                        lambda gid, coro: queued.append((gid, coro)))

    spoken = []

    async def fake_tts(*, profile_id, text, language, engine, model_size, **kw):
        spoken.append((profile_id, text, language, engine))
        # Line 1 runs long (3 s for a 2 s slot) to exercise time-fitting.
        secs = 3.0 if text.endswith("1") else 0.8
        buf = io.BytesIO()
        sf.write(buf, tone(300, secs), SR, format="WAV")
        return buf.getvalue()

    monkeypatch.setattr("backend.services.generation.generate_audio_sync", fake_tts)
    monkeypatch.setattr(dubbing, "_load_profiles", lambda sp: {
        k: SimpleNamespace(id=v, default_engine="qwen") for k, v in sp.items()})
    monkeypatch.setattr("backend.services.likeness_compare.available_models", lambda: [
        {"engine": "chatterbox", "model_size": "default", "downloaded": True}])
    return SimpleNamespace(src=src, queued=queued, spoken=spoken, llm=FakeLLM)


async def test_full_dub(env):
    job = dubbing.create_job(env.src, "clip.wav", "es", "en")
    await dubbing.analyze(job.id)
    job = dubbing.load_job(job.id)
    assert job.status == "review", job.error
    assert len(job.segments) == 3
    assert [s.speaker for s in job.segments] == [0, 1, 0]
    assert job.speakers == ["Speaker 1", "Speaker 2"]
    assert [s.translation for s in job.segments] == ["línea 1", "línea 2", "línea 3"]
    assert "Spanish" in env.llm.prompts[0][0]

    # Can't voice before choosing a Persona for every speaker.
    with pytest.raises(ValueError, match="Speaker 2"):
        dubbing.start_synthesis(job.id)
    dubbing.update_job(job.id, segments=[{"index": 2, "translation": "línea tres"}],
                       speaker_profiles={"0": "dad", "1": "kid"}, speakers=["Dad", ""])
    job = dubbing.start_synthesis(job.id, original_volume=0.1)
    assert job.speakers == ["Dad", "Speaker 2"]
    assert len(env.queued) == 1
    await env.queued[0][1]

    job = dubbing.load_job(job.id)
    assert job.status == "done", job.error
    # Qwen can speak Spanish, so the Persona's default engine is kept.
    assert [(p, t, e) for p, t, _, e in env.spoken] == [
        ("dad", "línea 1", "qwen"), ("kid", "línea 2", "qwen"), ("dad", "línea tres", "qwen")]
    first = job.segments[0]
    assert first.speedup == pytest.approx(dubbing.MAX_SPEEDUP, abs=0.01)
    # Lines never overlap.
    for a, b in zip(job.segments, job.segments[1:], strict=False):
        assert b.placed_start >= a.placed_end
    assert set(job.outputs) == {"audio", "srt_original", "srt_translated"}
    srt = (job.dir / "subtitles_translated.srt").read_text()
    assert "línea tres" in srt
    assert "-->" in srt


async def test_engine_falls_back_for_unsupported_language(env, monkeypatch):
    monkeypatch.setattr(dubbing, "_load_profiles", lambda sp: {
        k: SimpleNamespace(id=v, default_engine="luxtts") for k, v in sp.items()})
    job = dubbing.create_job(env.src, "clip.wav", "fr")
    await dubbing.analyze(job.id)
    dubbing.update_job(job.id, speaker_profiles={"0": "a", "1": "b"})
    dubbing.start_synthesis(job.id)
    await env.queued[0][1]
    assert {e for *_, e in env.spoken} == {"chatterbox"}


def test_parse_json_list():
    assert dubbing._parse_json_list('Sure: ["a", "b"]', 2) == ["a", "b"]
    assert dubbing._parse_json_list('["a"]', 2) is None
    assert dubbing._parse_json_list("no list", 1) is None


async def test_same_language_skips_llm(env):
    assert await dubbing.translate_lines(["hi"], "en", "en") == ["hi"]
    assert env.llm.prompts == []


def test_bad_language_and_ids(env):
    with pytest.raises(ValueError, match="Unsupported"):
        dubbing.create_job(env.src, "clip.wav", "xx")
    assert dubbing.load_job("../../etc") is None


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_mux_video(tmp_path):
    video = tmp_path / "in.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=64x64:d=2",
                    "-f", "lavfi", "-i", "sine=f=200:d=2", "-shortest", "-c:v", "libx264", "-c:a", "aac",
                    str(video)], check=True)
    audio = tmp_path / "dub.wav"
    sf.write(audio, tone(400, 2.0), SR)
    seg = dubbing.DubSegment(index=0, start=0.2, end=1.5, translation="hola")
    srt = tmp_path / "s.srt"
    dubbing.write_srt([seg], srt, "translation", placed=False)
    out = tmp_path / "out.mp4"
    dubbing.mux_video(video, audio, srt, out, "es")
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                            "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout.split()
    assert probe == ["video", "audio", "subtitle"]
