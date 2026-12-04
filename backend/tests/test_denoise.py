import numpy as np

from backend.utils.denoise import measure_noise, reduce_noise, should_clean

SR = 24000


def speechy(seconds=6.0, noise=0.02, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * SR)) / SR
    voice = 0.3 * np.sin(2 * np.pi * 180 * t) * (np.sin(2 * np.pi * 0.7 * t) > 0)  # talk / pause
    return (voice + noise * rng.standard_normal(t.size)).astype(np.float32), voice.astype(np.float32)


def test_noisy_sample_is_detected_and_cleaned():
    noisy, clean = speechy()
    level = measure_noise(noisy, SR)
    assert level.snr_db is not None
    assert should_clean(level)
    out = reduce_noise(noisy, SR)
    assert out.shape == noisy.shape
    # Noise in the pauses drops a lot; the voice keeps most of its level.
    pauses = clean == 0
    assert np.std(out[pauses]) < 0.35 * np.std(noisy[pauses])
    talk = ~pauses
    assert np.std(out[talk]) > 0.8 * np.std(clean[talk])


def test_clean_sample_left_alone():
    quiet, _ = speechy(noise=0.0002)
    assert not should_clean(measure_noise(quiet, SR))


def test_tiny_input():
    assert reduce_noise(np.zeros(10, dtype=np.float32), SR).size == 10
    assert measure_noise(np.zeros(10, dtype=np.float32), SR).snr_db is None
