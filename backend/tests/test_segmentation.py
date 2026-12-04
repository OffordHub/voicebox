"""Phrase segmentation and speaker grouping for Translate/Dub."""

import numpy as np

from backend.utils.segmentation import cluster_speakers, split_into_phrases

SR = 16000
RNG = np.random.default_rng(0)


def tone(seconds, f=180.0):
    t = np.arange(int(SR * seconds)) / SR
    return (0.3 * np.sin(2 * np.pi * f * t)).astype(np.float32)


def gap(seconds):
    return (0.001 * RNG.standard_normal(int(SR * seconds))).astype(np.float32)


def test_splits_at_pauses_and_bridges_short_gaps():
    audio = np.concatenate([gap(0.5), tone(1.0), gap(0.2), tone(1.0), gap(1.0), tone(2.0), gap(0.5)])
    segs = split_into_phrases(audio, SR)
    assert len(segs) == 2  # the 0.2 s gap is bridged, the 1.0 s pause splits
    assert segs[0].start < 0.6
    assert 2.6 < segs[0].end < 2.8
    assert 3.6 < segs[1].start < 3.8


def test_long_stretch_is_split():
    segs = split_into_phrases(np.concatenate([gap(0.3), tone(30.0), gap(0.3)]), SR, max_segment_s=12.0)
    assert len(segs) >= 3
    assert all(s.duration <= 12.0 + 0.2 for s in segs)


def test_silence_and_blips():
    assert split_into_phrases(gap(3.0), SR) == []
    assert split_into_phrases(np.zeros(0, dtype=np.float32), SR) == []
    assert split_into_phrases(np.concatenate([gap(1), tone(0.1), gap(1)]), SR) == []  # too short


def test_cluster_speakers_groups_by_voice():
    def unit(v):
        v = np.asarray(v, dtype=float)
        return v / np.linalg.norm(v)

    a = unit([1.0, 0.0, 0.1])
    b = unit([0.0, 1.0, 0.1])
    a2 = unit(a + 0.05)
    assert cluster_speakers([b, a, a2, None, b]) == [0, 1, 1, 0, 0]
    assert cluster_speakers([]) == []
    assert cluster_speakers([None, None]) == [0, 0]
