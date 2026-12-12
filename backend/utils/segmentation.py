"""Split speech into phrase-sized segments at natural pauses.

Used by Translate/Dub: each segment is transcribed, translated and re-spoken
on its own, then placed back at its original time. Segments are cut in the
middle of pauses (never mid-word), short gaps inside a sentence are bridged,
and very long stretches are split at their quietest moment so each line stays
short enough to translate and time-fit well.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .sample_prep import FRAME_S, _frame_db, _runs, _speech_mask

DEFAULT_MIN_PAUSE_S = 0.45   # gaps shorter than this stay inside a phrase
DEFAULT_MAX_SEGMENT_S = 12.0
DEFAULT_MIN_SEGMENT_S = 0.5
EDGE_PAD_S = 0.08


@dataclass
class Segment:
    start: float
    end: float

    @property
    def duration(self) -> float:
        return self.end - self.start


def split_into_phrases(
    audio: np.ndarray,
    sr: int,
    *,
    min_pause_s: float = DEFAULT_MIN_PAUSE_S,
    max_segment_s: float = DEFAULT_MAX_SEGMENT_S,
    min_segment_s: float = DEFAULT_MIN_SEGMENT_S,
) -> list[Segment]:
    """Phrase segments (seconds) covering the speech in *audio*."""
    audio = np.asarray(audio, dtype=np.float32)
    if audio.size == 0:
        return []
    db = _frame_db(audio, sr)
    speech = _speech_mask(db)
    total = len(speech)
    if not speech.any():
        return []

    # Speech runs, with short gaps bridged.
    runs = _runs(speech, True)
    min_gap = int(min_pause_s / FRAME_S)
    merged: list[list[int]] = []
    for start, end in runs:
        if merged and start - merged[-1][1] < min_gap:
            merged[-1][1] = end
        else:
            merged.append([start, end])

    # Split anything too long at its quietest point (between words).
    max_f = int(max_segment_s / FRAME_S)
    smooth = np.convolve(db, np.ones(5) / 5, mode="same")
    pieces: list[tuple[int, int]] = []
    stack = [tuple(m) for m in merged]
    while stack:
        a, b = stack.pop(0)
        if b - a <= max_f:
            pieces.append((a, b))
            continue
        lo, hi = a + max_f // 3, b - max_f // 3
        cut = lo + int(np.argmin(smooth[lo:hi])) if hi > lo else a + max_f
        stack[0:0] = [(a, cut), (cut, b)]

    pad = int(EDGE_PAD_S / FRAME_S)
    out = []
    for a, b in pieces:
        if (b - a) * FRAME_S < min_segment_s:
            continue
        a2, b2 = max(0, a - pad), min(total, b + pad)
        out.append(Segment(round(a2 * FRAME_S, 3), round(b2 * FRAME_S, 3)))
    return out


def cluster_speakers(vectors: list[np.ndarray | None], threshold: float = 0.75) -> list[int]:
    """Group segments by voice: greedy clustering on speaker embeddings
    (cosine similarity to each cluster's running mean). Returns a speaker
    index per segment; segments without an embedding join speaker 0."""
    centroids: list[np.ndarray] = []
    counts: list[int] = []
    labels: list[int] = []
    for v in vectors:
        if v is None:
            labels.append(0)
            continue
        best, best_sim = -1, -1.0
        for i, c in enumerate(centroids):
            sim = float(np.dot(v, c / (np.linalg.norm(c) or 1.0)))
            if sim > best_sim:
                best, best_sim = i, sim
        if best >= 0 and best_sim >= threshold:
            counts[best] += 1
            centroids[best] = centroids[best] + (v - centroids[best]) / counts[best]
            labels.append(best)
        else:
            centroids.append(np.asarray(v, dtype=np.float64))
            counts.append(1)
            labels.append(len(centroids) - 1)
    if not centroids:
        return [0] * len(vectors)
    # Number speakers by first appearance.
    order: dict[int, int] = {}
    for lab in labels:
        order.setdefault(lab, len(order))
    return [order[lab] for lab in labels]
