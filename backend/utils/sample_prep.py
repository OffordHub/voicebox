"""Pick the cleanest stretch of a voice sample, cut only at pauses.

Zero-shot cloners such as Qwen3-TTS condition on the reference audio *and* its
transcript. If the two disagree (a word half-captured at the edge of the clip,
or a transcript that stops early) the model speaks the leftover words before
the requested text ("Ball in the stocking, Daddy, can we play dolls").

``prepare_reference_sample`` avoids that by construction:

1. find pauses with a simple energy detector,
2. choose the best window of whole phrases between two pauses
   (about 8-20 s, scored on loudness, clipping and silence),
3. shorten long silences inside it,
4. pad a short silent buffer at both ends so the model has a clean edge.

The caller then transcribes *only the kept audio*, so audio and transcript
always match.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

FRAME_S = 0.02
MIN_PAUSE_S = 0.25          # a gap at least this long counts as a phrase boundary
MAX_INNER_PAUSE_S = 0.7     # longer silences inside the kept window are shortened to this
LEAD_PAD_S = 0.15
TAIL_PAD_S = 0.5            # trailing silence stops the model running on from the last word
DEFAULT_MIN_S = 8.0
DEFAULT_MAX_S = 20.0
DEFAULT_TARGET_S = 15.0
NATURAL_MAX_S = 29.0        # profiles accept samples up to 30 s


@dataclass
class PreparedSample:
    audio: np.ndarray
    sample_rate: int
    original_seconds: float
    kept_seconds: float
    start_seconds: float
    end_seconds: float
    notes: list[str] = field(default_factory=list)
    # The chosen window as recorded (natural room tone, no added digital
    # silence). Transcribe this, not ``audio``: Whisper tends to hallucinate
    # looping words ("airplane airplane ...") over pure digital silence. It
    # holds exactly the same words as ``audio``.
    transcription_audio: np.ndarray | None = None

    @property
    def trimmed(self) -> bool:
        return self.kept_seconds < self.original_seconds - 0.05


def _frame_db(audio: np.ndarray, sr: int) -> np.ndarray:
    n = max(1, int(sr * FRAME_S))
    usable = len(audio) // n * n
    if usable == 0:
        return np.array([-100.0])
    frames = audio[:usable].reshape(-1, n)
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12)
    return 20.0 * np.log10(rms + 1e-12)


QUIET_DBFS = -50.0  # loudest speech below this means nothing usable was recorded


def _speech_mask(db: np.ndarray) -> np.ndarray:
    """True for frames that contain speech.

    The threshold adapts to the clip. Normally it sits between the quietest
    frames (room noise) and the loudest (speech). When there is hardly any
    silence, for example a child talking non-stop, the quietest frames are
    speech too, so the threshold is set relative to the loud end instead and
    only real dips between words fall below it.
    """
    floor = float(np.percentile(db, 5))
    loud = float(np.percentile(db, 95))
    if loud < QUIET_DBFS:
        return np.zeros_like(db, dtype=bool)
    if loud - floor < 15.0:
        threshold = loud - 25.0
    else:
        threshold = max(floor + 10.0, floor + 0.45 * (loud - floor))
    return db > threshold


def _runs(mask: np.ndarray, value: bool) -> list[tuple[int, int]]:
    """[start, end) frame ranges where mask == value."""
    out, start = [], None
    for i, m in enumerate(mask):
        if m == value and start is None:
            start = i
        elif m != value and start is not None:
            out.append((start, i))
            start = None
    if start is not None:
        out.append((start, len(mask)))
    return out


def _score(seg_db: np.ndarray, seg_audio: np.ndarray, speech: np.ndarray, target_frames: int) -> float:
    n = len(seg_db)
    if n == 0:
        return -1e9
    speech_ratio = float(speech.mean())
    clipped = float((np.abs(seg_audio) > 0.98).mean())
    level = float(np.percentile(seg_db, 90))
    length_fit = 1.0 - min(1.0, abs(n - target_frames) / target_frames)
    score = 2.0 * speech_ratio + 1.0 * length_fit
    score -= 40.0 * clipped
    if level < -40.0:
        score -= 1.0
    return score


def _pause_boundaries(speech: np.ndarray, min_pause_frames: int) -> list[int]:
    """Frame indexes in the middle of every pause at least *min_pause_frames* long,
    plus the recording's edges when they are silent."""
    total = len(speech)
    out: list[int] = [0] if not speech[0] else []
    for start, end in _runs(speech, False):
        if start == 0 or end >= total:
            continue
        if end - start >= min_pause_frames:
            out.append((start + end) // 2)
    if not speech[-1]:
        out.append(total)
    return out


def _quiet_points(db: np.ndarray, speech: np.ndarray, radius: int = 8) -> list[int]:
    """Local loudness minima (the dips between words), for recordings with
    few real pauses. Includes silent recording edges."""
    total = len(db)
    if total < 3:
        return []
    smooth = np.convolve(db, np.ones(5) / 5, mode="same")
    limit = float(np.percentile(smooth, 40))
    out: list[int] = [0] if not speech[0] else []
    for i in range(radius, total - radius):
        window = smooth[i - radius:i + radius + 1]
        if smooth[i] <= limit and smooth[i] == window.min():
            if not out or i - out[-1] > radius:
                out.append(i)
    if not speech[-1]:
        out.append(total)
    return out


def _shorten_inner_pauses(audio: np.ndarray, sr: int) -> np.ndarray:
    db = _frame_db(audio, sr)
    speech = _speech_mask(db)
    n = int(sr * FRAME_S)
    keep_frames = int(MAX_INNER_PAUSE_S / FRAME_S)
    pieces, cursor = [], 0
    for start, end in _runs(speech, False):
        if start == 0 or end >= len(speech):
            continue  # leading/trailing silence is handled by padding
        if end - start > keep_frames:
            cut_from = (start + keep_frames // 2) * n
            cut_to = (end - keep_frames // 2) * n
            pieces.append(audio[cursor:cut_from])
            cursor = cut_to
    pieces.append(audio[cursor:])
    return np.concatenate(pieces) if pieces else audio


def prepare_reference_sample(
    audio: np.ndarray,
    sr: int,
    *,
    min_seconds: float = DEFAULT_MIN_S,
    max_seconds: float = DEFAULT_MAX_S,
    target_seconds: float = DEFAULT_TARGET_S,
    keep_natural: bool = False,
) -> PreparedSample:
    """*keep_natural*: keep as much of the recording as fits (up to ~29 s,
    still cut at pauses and without half-words at the edges) and leave the
    speaker's pauses alone, instead of the tighter 8-20 s with long pauses
    shortened. A real user's clone sounded more like him from untrimmed
    recordings."""
    if keep_natural:
        max_seconds = target_seconds = NATURAL_MAX_S
    audio = np.asarray(audio, dtype=np.float32)
    original = len(audio) / sr if sr else 0.0
    notes: list[str] = []

    db = _frame_db(audio, sr)
    speech = _speech_mask(db)
    n = int(sr * FRAME_S)
    total_frames = len(db)

    voiced = np.where(speech)[0]
    if len(voiced) == 0:
        capped = audio[: int(sr * max_seconds)]
        return PreparedSample(capped, sr, original, round(len(capped) / sr, 2), 0.0,
                              round(len(capped) / sr, 2),
                              ["No clear speech detected. Try recording closer to the microphone."],
                              transcription_audio=capped)

    min_f = int(min_seconds / FRAME_S)
    max_f = int(max_seconds / FRAME_S)
    target_f = int(target_seconds / FRAME_S)

    def pick(boundaries: list[int]) -> tuple[int, int] | None:
        best, best_score = None, -1e18
        for i in range(len(boundaries)):
            for j in range(i + 1, len(boundaries)):
                a, b = boundaries[i], boundaries[j]
                if b - a > max_f:
                    break
                if b - a < min_f:
                    continue
                s = _score(db[a:b], audio[a * n:b * n], speech[a:b], target_f)
                if s > best_score:
                    best, best_score = (a, b), s
        return best

    # 1. Cut in the middle of real pauses, accepting shorter pauses if needed.
    #    The start and end of the recording count only when they are silent,
    #    so a word cut off by starting or stopping mid-word is dropped.
    best, boundaries = None, []
    for pause_s in (MIN_PAUSE_S, 0.15, 0.08):
        boundaries = _pause_boundaries(speech, int(pause_s / FRAME_S))
        best = pick(boundaries)
        if best:
            break

    # 2. Hardly any pauses (fast, continuous talking): cut at the quietest
    #    moments between words instead.
    if best is None:
        soft = _quiet_points(db, speech)
        best = pick(soft)
        if best:
            boundaries = soft
            notes.append("There were few clear pauses, so the clip was cut at the quietest "
                         "moments between words.")

    # 3. Still nothing in range: a short recording, or one long run of speech.
    if best is None:
        spans = [(boundaries[i], boundaries[j])
                 for i in range(len(boundaries)) for j in range(i + 1, len(boundaries))
                 if boundaries[j] - boundaries[i] <= max_f]
        if spans:
            best = max(spans, key=lambda sp: sp[1] - sp[0])
        else:
            best = (max(0, int(voiced[0]) - 5), min(total_frames, int(voiced[-1]) + 5))

    # Never keep more than the maximum: end at the quietest frame in range.
    a, b = best
    if b - a > max_f:
        lo, hi = a + min(min_f, max_f), min(a + max_f, total_frames)
        b = lo + int(np.argmin(db[lo:hi])) if hi > lo else a + max_f
        notes.append("No natural break was found, so the clip ends at the quietest moment "
                     "within 20 seconds.")
    # Only mention cut-off words when the kept window actually left them out.
    if speech[0] and a > 0:
        notes.insert(0, "The recording starts mid-word, so the first phrase was left out.")
    if speech[-1] and b < total_frames:
        notes.insert(1 if speech[0] and a > 0 else 0,
                     "The recording ends mid-word, so the last phrase was left out.")
    if (b - a) * FRAME_S < min_seconds:
        notes.append(f"Under {min_seconds:.0f} seconds of clear speech. A longer recording "
                     "usually clones better.")
    best = (a, b)

    a, b = best
    clip = audio[a * n:b * n]

    # Trim edge silence inside the window, then shorten long inner pauses.
    clip_db = _frame_db(clip, sr)
    clip_speech = np.where(_speech_mask(clip_db))[0]
    if len(clip_speech):
        clip = clip[clip_speech[0] * n:(clip_speech[-1] + 1) * n]
    if not keep_natural:
        before = len(clip)
        clip = _shorten_inner_pauses(clip, sr)
        if len(clip) < before - sr * 0.2:
            notes.append("Long pauses were shortened.")

    out = np.concatenate([
        np.zeros(int(sr * LEAD_PAD_S), dtype=np.float32),
        clip.astype(np.float32),
        np.zeros(int(sr * TAIL_PAD_S), dtype=np.float32),
    ])
    return PreparedSample(
        audio=out,
        sample_rate=sr,
        original_seconds=round(original, 2),
        kept_seconds=round(len(out) / sr, 2),
        start_seconds=round(a * FRAME_S, 2),
        end_seconds=round(b * FRAME_S, 2),
        notes=notes,
        transcription_audio=audio[a * n:b * n].copy(),
    )
