"""Likeness Lab: how much does a generated clip sound like the real person?

Two views of the same question:

1. **Likeness score** (voiceprint). The clip's speaker embedding is compared
   with the Persona's real samples. The raw similarity is scaled against how
   similar the person's *own* recordings are to each other, so 100% means
   "as close as your own recordings are to one another" and a naturally
   varied voice (a child doing voices) isn't marked down for it.

2. **Characteristics** (signal analysis, utils/voice_analysis.py). Pitch,
   pitch variation, speed, brightness, breathiness, loudness variation and
   pauses of the real samples vs. the clip, with plain-language differences
   and tips.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np
from sqlalchemy.orm import Session

from .. import config
from ..database import Generation as DBGeneration, ProfileSample as DBProfileSample, VoiceProfile as DBVoiceProfile
from ..utils import voice_analysis
from . import voiceprint

logger = logging.getLogger(__name__)

# Similarity typical of two *different* people with this encoder; scores at or
# below it read as 0% likeness. Real family measurement: a father vs. his
# daughter's Persona scored 0.66, which reads as about 20% here.
DIFFERENT_SPEAKER_SIMILARITY = 0.60
# Used when a Persona has a single sample (no self-consistency to measure).
DEFAULT_SELF_SIMILARITY = 0.86

_stats_cache: dict[tuple, voice_analysis.VoiceStats | None] = {}
_stats_lock = threading.Lock()


def _load(path: Path) -> tuple[np.ndarray, int]:
    from ..utils.audio import load_audio

    return load_audio(str(path), sample_rate=voice_analysis.SR)


def persona_characteristics(db: Session, profile_id: str) -> voice_analysis.VoiceStats | None:
    """Combined characteristics of a Persona's speech samples (singing excluded)."""
    samples = db.query(DBProfileSample).filter_by(profile_id=profile_id).all()
    entries = []
    for s in samples:
        if (getattr(s, "style", None) or "natural") == "singing":
            continue
        path = config.resolve_storage_path(s.audio_path)
        if path and Path(path).exists():
            entries.append((s, Path(path)))
    if not entries:
        return None
    key = tuple(sorted((s.id, p.stat().st_mtime, s.reference_text) for s, p in entries))
    with _stats_lock:
        if key in _stats_cache:
            return _stats_cache[key]
    stats = []
    for s, p in entries:
        try:
            audio, sr = _load(p)
            stats.append(voice_analysis.analyze(audio, sr, s.reference_text))
        except Exception:
            logger.exception("Could not analyze sample %s", s.id)
    combined = voice_analysis.combine(stats)
    with _stats_lock:
        _stats_cache[key] = combined
    return combined


def likeness_score(db: Session, profile_id: str, audio: np.ndarray, sr: int) -> dict:
    """Voiceprint likeness of *audio* to the Persona, as a 0-100 score."""
    if not voiceprint.is_available():
        return {"available": False}
    vec = voiceprint.embed_audio(audio, sr)
    pairs = voiceprint.sample_voiceprints(db, profile_id)
    vectors = [v for s, v in pairs if (getattr(s, "style", None) or "natural") != "singing"] or [
        v for _, v in pairs
    ]
    if vec is None or not vectors:
        return {"available": False}
    similarity = voiceprint.nearest_similarity(vec, vectors)
    own = voiceprint.leave_one_out_scores(vectors)
    self_similarity = float(np.median(own)) if own else DEFAULT_SELF_SIMILARITY
    self_similarity = max(self_similarity, DIFFERENT_SPEAKER_SIMILARITY + 0.1)
    scaled = (similarity - DIFFERENT_SPEAKER_SIMILARITY) / (self_similarity - DIFFERENT_SPEAKER_SIMILARITY)
    score = round(100 * float(np.clip(scaled, 0.0, 1.0)))
    if score >= 85:
        verdict = "very close"
    elif score >= 65:
        verdict = "close"
    elif score >= 40:
        verdict = "somewhat like"
    else:
        verdict = "not much like"
    return {
        "available": True,
        "score": score,
        "verdict": verdict,
        "similarity": round(similarity, 3),
        "self_similarity": round(self_similarity, 3),
        "sample_count": len(vectors),
    }


_TIPS = {
    ("pitch_hz", "higher"): "Try another voice model (the engine menu), or add a sample of you "
                            "speaking relaxed in your normal register.",
    ("pitch_hz", "lower"): "Try another voice model, or add a livelier sample. A tired or quiet "
                           "recording can pull the voice down.",
    ("brightness_hz", "darker, more muffled"): "Samples recorded on AirPods or in a big room sound "
                                               "muffled. Re-record close to a good microphone.",
    ("brightness_hz", "brighter, thinner"): "Bluetooth and phone-call recordings sound thin. "
                                            "Re-record on a good microphone, 2 to 4 inches away.",
    ("pitch_variation_st", "flatter, more monotone"): "Add unscripted, expressive samples (tell a "
                                                      "story), or try the Excited or Happy style.",
    ("pitch_variation_st", "more melodic"): "Add calmer samples, or use the Calm or Natural style.",
    ("speaking_rate_wps", "faster"): "Add samples where you speak at your usual pace; read-aloud "
                                     "samples are often slower or faster than real speech.",
    ("speaking_rate_wps", "slower"): "Add unscripted samples at your usual pace.",
    ("breathiness", "breathier, more airy"): "Background noise in samples can come out as "
                                             "breathiness. Re-record somewhere quieter.",
}


def tips_for(score: dict, differences: list[dict]) -> list[str]:
    tips = []
    for d in differences:
        if d["noticeable"]:
            tip = _TIPS.get((d["key"], d["direction"]))
            if tip and tip not in tips:
                tips.append(tip)
    if score.get("available") and score.get("score", 100) < 65:
        tips.append("Generate the same line with a different voice model and compare scores. "
                    "Models differ a lot from voice to voice.")
    if score.get("available") and score.get("sample_count", 0) < 3:
        tips.append("Add more samples (different moods, unscripted). The voiceprint and the "
                    "clone both improve with more of your voice.")
    return tips


def generation_likeness(db: Session, generation_id: str) -> dict:
    gen = db.query(DBGeneration).filter_by(id=generation_id).first()
    if gen is None:
        raise LookupError("Generation not found")
    if not gen.audio_path:
        raise ValueError("This generation has no audio yet")
    profile = db.query(DBVoiceProfile).filter_by(id=gen.profile_id).first()
    name = profile.name if profile else "the speaker"
    path = config.resolve_storage_path(gen.audio_path)
    if path is None or not Path(path).exists():
        raise ValueError("Generated audio file not found")

    audio, sr = _load(Path(path))
    result = score_audio(db, gen.profile_id, audio, sr, gen.text, name)
    return {
        "generation_id": gen.id,
        "profile_id": gen.profile_id,
        "profile_name": name,
        "engine": gen.engine,
        **result,
    }


def score_audio(db: Session, profile_id: str, audio: np.ndarray, sr: int, text: str, name: str) -> dict:
    """Likeness score + characteristics comparison for any clip of *profile_id*."""
    score = likeness_score(db, profile_id, audio, sr)
    generated = voice_analysis.analyze(audio, sr, text)
    real = persona_characteristics(db, profile_id)
    differences = voice_analysis.compare(real, generated, name) if real else []
    return {
        "likeness": score,
        "real": real.to_dict() if real else None,
        "generated": generated.to_dict(),
        "differences": differences,
        "tips": tips_for(score, differences),
    }
