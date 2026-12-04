"""Voiceprints: check that a sample sounds like the Persona it is added to.

A voiceprint is a 256-number speaker embedding from Chatterbox's voice
encoder (MIT; ~6 MB weights from ``ResembleAI/chatterbox``). Two clips of the
same person give vectors pointing the same way, so their cosine similarity is
high; different people score lower.

Each sample stores its own voiceprint. New samples are scored against
the Persona's closest existing sample (see ``nearest_similarity``), so the
check sharpens as samples are added, and against every other Persona, which lets the app say "this
sounds like Sophia, not Ryan" before a wrong sample is saved.

Tolerance adapts per Persona: one whose own samples vary a lot (a child
doing voices) gets a wider "still the same person" zone than a steady adult
voice. With a single sample the comparison is unreliable, so warnings are
gentler until more samples exist.

The encoder is optional at runtime. If it can't load (offline before the
weights were ever downloaded, missing package), every check reports
``available: False`` and nothing is blocked.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from sqlalchemy import or_
from sqlalchemy.orm import Session

from .. import config
from ..database import ProfileSample as DBProfileSample, VoiceProfile as DBVoiceProfile

logger = logging.getLogger(__name__)

MODEL_ID = "chatterbox-ve-v1"
ENCODER_REPO = "ResembleAI/chatterbox"
ENCODER_FILE = "ve.safetensors"

# Cosine similarity bands for this encoder (Resemblyzer-style LSTM). Same-speaker
# clips usually land around 0.80-0.95, different speakers 0.45-0.75. A Persona's
# own spread can widen them (see thresholds_for).
#
# Calibrated 2026-12-02 on a real family (Chatterbox voice encoder, Mac): a
# father's new recording scored 0.94 against his own Persona and 0.66 against
# his daughter's. Family members are closer than strangers, so the mismatch
# line sits above that 0.66 even for a single-sample Persona (0.74 - 0.04).
MATCH_SIMILARITY = 0.80
MISMATCH_SIMILARITY = 0.74
MIN_MISMATCH_SIMILARITY = 0.60   # never accept below this without asking, however varied the voice
SINGLE_SAMPLE_SLACK = 0.04       # gentler with only one sample to compare against
# Another Persona must beat the target by this much before we suggest it instead.
OTHER_PROFILE_MARGIN = 0.05
# Saying "this sounds like Sophia" needs a strong match on its own, whatever
# Sophia's adaptive tolerance is. Her tolerance is widened so her many voices
# aren't flagged as strangers; it must not make every child sound like her.
# (Real case: a 12-year-old son's first sample was suggested as his sister.)
SUGGEST_SIMILARITY = 0.86
# A sample whose average fit sits this far below the others' is pointed out
# as the odd one out in the sample list.
LEAST_LIKE_GAP = 0.04

Embedder = Callable[[np.ndarray, int], np.ndarray]


# ── encoder ────────────────────────────────────────────────────────────────

_encoder = None
_encoder_lock = threading.Lock()
_encoder_error: str | None = None
_embedder_override: Embedder | None = None  # tests


def set_embedder_for_tests(fn: Embedder | None) -> None:
    global _embedder_override
    _embedder_override = fn


def _load_encoder():
    global _encoder, _encoder_error
    if _encoder is not None or _encoder_error is not None:
        return _encoder
    with _encoder_lock:
        if _encoder is not None or _encoder_error is not None:
            return _encoder
        try:
            from chatterbox.models.voice_encoder import VoiceEncoder
            from huggingface_hub import hf_hub_download
            from safetensors.torch import load_file

            path = hf_hub_download(ENCODER_REPO, ENCODER_FILE)
            ve = VoiceEncoder()
            ve.load_state_dict(load_file(path))
            ve.to("cpu").eval()  # tiny model; keep it off the GPU the TTS engines use
            _encoder = ve
        except Exception as e:  # pragma: no cover - depends on the install
            _encoder_error = str(e)
            logger.warning("Voiceprint encoder unavailable: %s", e)
    return _encoder


def is_available() -> bool:
    return _embedder_override is not None or _load_encoder() is not None


def embed_audio(audio: np.ndarray, sample_rate: int) -> np.ndarray | None:
    """L2-normalized speaker embedding for a clip, or None if unavailable."""
    if _embedder_override is not None:
        vec = np.asarray(_embedder_override(audio, sample_rate), dtype=np.float32)
    else:
        ve = _load_encoder()
        if ve is None:
            return None
        vec = ve.embeds_from_wavs([np.asarray(audio, dtype=np.float32)], sample_rate, as_spk=True)
        vec = np.asarray(vec, dtype=np.float32)
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm > 0 else None


def embed_file(path: str | Path) -> np.ndarray | None:
    from ..utils.audio import load_audio

    audio, sr = load_audio(str(path), sample_rate=16000)
    return embed_audio(audio, sr)


# ── storage ────────────────────────────────────────────────────────────────


def _encode(vec: np.ndarray) -> str:
    return json.dumps([round(float(x), 5) for x in vec])


def _decode(text: str | None) -> np.ndarray | None:
    if not text:
        return None
    try:
        return np.asarray(json.loads(text), dtype=np.float32)
    except (ValueError, TypeError):
        return None


def store_sample_voiceprint(sample: DBProfileSample, vec: np.ndarray | None = None) -> bool:
    """Compute (unless given) and attach a voiceprint to *sample*. Caller commits."""
    if vec is None:
        path = config.resolve_storage_path(sample.audio_path)
        if path is None or not Path(path).exists():
            return False
        vec = embed_file(path)
    if vec is None:
        return False
    sample.voiceprint = _encode(vec)
    sample.voiceprint_model = MODEL_ID
    return True


def sample_voiceprints(db: Session, profile_id: str) -> list[tuple[DBProfileSample, np.ndarray]]:
    """Voiceprints for every sample of a profile, computing missing ones once."""
    samples = db.query(DBProfileSample).filter_by(profile_id=profile_id).all()
    out, changed = [], False
    for s in samples:
        vec = _decode(s.voiceprint) if s.voiceprint_model == MODEL_ID else None
        if vec is None and is_available():
            try:
                if store_sample_voiceprint(s):
                    vec = _decode(s.voiceprint)
                    changed = True
            except Exception:
                logger.exception("Could not compute voiceprint for sample %s", s.id)
        if vec is not None:
            out.append((s, vec))
    if changed:
        db.commit()
    return out


# ── scoring ────────────────────────────────────────────────────────────────


def centroid(vectors: list[np.ndarray]) -> np.ndarray | None:
    if not vectors:
        return None
    mean = np.mean(np.stack(vectors), axis=0)
    norm = float(np.linalg.norm(mean))
    return mean / norm if norm > 0 else None


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.clip(np.dot(a, b), -1.0, 1.0))


def nearest_similarity(vec: np.ndarray, vectors: list[np.ndarray]) -> float:
    """Similarity to the closest sample, not to the average.

    A Persona can cover several distinct voices (a child's silly voice and
    normal voice, or a sample the user confirmed). Their average sits between
    them and resembles almost anyone, so comparing with the average lets
    strangers through. Comparing with the nearest sample accepts a clip that
    matches any of the Persona's voices and rejects one that matches none.
    """
    return max(similarity(vec, v) for v in vectors)


def leave_one_out_scores(vectors: list[np.ndarray]) -> list[float]:
    """Each sample's similarity to its closest *other* sample."""
    if len(vectors) < 2:
        return []
    return [nearest_similarity(v, vectors[:i] + vectors[i + 1:]) for i, v in enumerate(vectors)]


@dataclass
class Thresholds:
    match: float
    mismatch: float
    confidence: str  # "low" (0-1 samples), "medium" (2-3), "high" (4+)


def thresholds_for(vectors: list[np.ndarray]) -> Thresholds:
    """Adapt the bands to how much this Persona's own samples vary."""
    n = len(vectors)
    if n <= 1:
        return Thresholds(MATCH_SIMILARITY - SINGLE_SAMPLE_SLACK,
                          MISMATCH_SIMILARITY - SINGLE_SAMPLE_SLACK, "low")
    loo = np.asarray(leave_one_out_scores(vectors))
    # Median and MAD rather than mean and std, so one wrong sample can't widen
    # the tolerance enough to hide itself.
    center = float(np.median(loo))
    spread = 1.4826 * float(np.median(np.abs(loo - center)))
    # A sample about as far out as this Persona's own natural variation is still "them".
    natural_low = center - 2.5 * spread - 0.03
    match = min(MATCH_SIMILARITY, center - spread)
    mismatch = max(MIN_MISMATCH_SIMILARITY, min(MISMATCH_SIMILARITY, natural_low))
    match = max(match, mismatch + 0.02)
    return Thresholds(match, mismatch, "medium" if n <= 3 else "high")


def verdict(score: float, th: Thresholds) -> str:
    if score >= th.match:
        return "match"
    if score >= th.mismatch:
        return "different"
    return "mismatch"


def check_against_profiles(
    db: Session,
    vec: np.ndarray,
    profile_id: str | None = None,
) -> dict:
    """Score *vec* against *profile_id* (if given) and every other cloned profile."""
    profiles = (
        db.query(DBVoiceProfile)
        .filter(or_(DBVoiceProfile.voice_type == "cloned", DBVoiceProfile.voice_type.is_(None)))
        .all()
    )
    results = []
    target = None
    for p in profiles:
        pairs = sample_voiceprints(db, p.id)
        vectors = [v for _, v in pairs]
        if not vectors:
            if p.id == profile_id:
                target = {"profile_id": p.id, "name": p.name, "similarity": None,
                          "verdict": "new", "sample_count": 0, "confidence": "low"}
            continue
        th = thresholds_for(vectors)
        score = nearest_similarity(vec, vectors)
        entry = {
            "profile_id": p.id,
            "name": p.name,
            "similarity": round(score, 3),
            "verdict": verdict(score, th),
            "sample_count": len(vectors),
            "confidence": th.confidence,
        }
        results.append(entry)
        if p.id == profile_id:
            target = entry

    results.sort(key=lambda r: r["similarity"], reverse=True)
    others = [r for r in results if r["profile_id"] != profile_id]
    # Suggest another Persona when it fits clearly better than the target, even
    # if the target only rates the clip "different" (a parent's recording added
    # to a child's Persona) and even if the other Persona's own rating is
    # "different" too (a new microphone or room). With no target (creating a
    # Persona), only a real match is worth suggesting.
    suggestion = None
    if others:
        best = others[0]
        strong = best["similarity"] >= SUGGEST_SIMILARITY
        if target is None or target["similarity"] is None:
            if best["verdict"] == "match" and strong:
                suggestion = best
        elif best["verdict"] != "mismatch" and \
                best["similarity"] >= target["similarity"] + OTHER_PROFILE_MARGIN and \
                best["similarity"] >= MISMATCH_SIMILARITY:
            suggestion = best
    return {"available": True, "profile": target, "suggestion": suggestion, "matches": results}


def sample_consistency(db: Session, profile_id: str) -> dict:
    """How well each sample fits the rest of its Persona."""
    pairs = sample_voiceprints(db, profile_id)
    vectors = [v for _, v in pairs]
    if len(vectors) < 2:
        return {"available": is_available(), "samples": [
            {"sample_id": s.id, "similarity": None, "verdict": "new",
             "confirmed_by_user": bool(s.confirmed_by_user)} for s, _ in pairs
        ]}
    loo = leave_one_out_scores(vectors)
    rows = []
    for i, ((s, _), score) in enumerate(zip(pairs, loo, strict=True)):
        # Judge each sample by the tolerance its *siblings* set, so an odd
        # sample out doesn't loosen the bar it is measured against.
        others = vectors[:i] + vectors[i + 1:]
        th = thresholds_for(others)
        # "Fit" shown to the user: average similarity to every other sample,
        # which exposes an outlier better than its single closest neighbor.
        fit = float(np.mean([similarity(vectors[i], o) for o in others]))
        rows.append({"sample_id": s.id, "similarity": round(score, 3), "fit": round(fit, 3),
                     "verdict": verdict(score, th), "confirmed_by_user": bool(s.confirmed_by_user)})
    # Point out the least consistent sample when it stands apart from the rest.
    if len(rows) >= 3:
        fits = [r["fit"] for r in rows]
        lowest = min(rows, key=lambda r: r["fit"])
        if lowest["fit"] <= float(np.median(fits)) - LEAST_LIKE_GAP:
            lowest["least_like_others"] = True
    return {"available": True, "samples": rows}
