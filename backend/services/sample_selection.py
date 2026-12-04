"""Pick which of a Persona's samples to clone from, for a requested style.

Voicebox used to glue every sample together into one reference. That works
for two or three clips but not for a Persona with many: zero-shot cloners use
only a short reference (Chatterbox ~10 s), and a long blend of moods averages
the voice out instead of matching the one asked for.

Selection, in order:

1. **Style.** Samples tagged with the requested style first. "Natural" (or
   untagged) samples only fill in when the style has too little audio. Other
   styles are left out, so an "excited" line isn't cloned from a calm sample.
2. **Fit.** Within a style, samples that best match the Persona's voiceprint
   come first; samples flagged as a different person are skipped unless the
   user confirmed them.
3. **Enough, not everything.** Stop at about ``TARGET_SECONDS`` of audio.

"Singing" samples are never used for speech (they make output sing-song);
they are kept for range analysis and a future singing feature.
"""

from __future__ import annotations

from dataclasses import dataclass

STYLES: tuple[str, ...] = (
    "natural",
    "calm",
    "happy",
    "excited",
    "curious",
    "serious",
    "sad",
    "silly",
    "whisper",
    "singing",
)
DEFAULT_STYLE = "natural"
NON_SPEECH_STYLES = frozenset({"singing"})

TARGET_SECONDS = 10.0     # enough reference audio for every engine (Chatterbox uses ~10 s)
MIN_SECONDS = 6.0         # below this, borrow "natural" samples to fill in
MAX_SAMPLES = 4
MIN_CONSISTENT_SECONDS = 20.0  # enough matching audio to drop the odd ones out


@dataclass
class SampleInfo:
    id: str
    style: str | None
    duration: float
    fit: float | None = None          # voiceprint similarity to the other samples
    verdict: str | None = None        # match | different | mismatch | new
    confirmed: bool = False
    enabled: bool = True              # "Use for cloning" switch


def normalize_style(style: str | None) -> str:
    style = (style or DEFAULT_STYLE).strip().lower()
    return style if style in STYLES else DEFAULT_STYLE


# How much reference audio to clone from. Voicebox originally glued every sample
# together ("all"), and a real user's clone sounded more like him that way than
# with only the best ~10 s ("focused"), so "all" is the default, capped so a
# 47-sample Detailed Persona doesn't become a six-minute reference.
REFERENCE_MODES: dict[str, tuple[float, int]] = {
    # mode: (target seconds, max samples)
    "all": (90.0, 40),
    "extended": (30.0, 8),
    "focused": (TARGET_SECONDS, MAX_SAMPLES),
}
DEFAULT_REFERENCE_MODE = "all"


def normalize_reference_mode(mode: str | None) -> str:
    return mode if mode in REFERENCE_MODES else DEFAULT_REFERENCE_MODE


def choose_samples(
    samples: list[SampleInfo],
    style: str | None = None,
    reference_mode: str | None = "focused",
) -> list[SampleInfo]:
    """Return the samples to build the cloning reference from (never empty if
    *samples* isn't)."""
    if not samples:
        return []
    wanted = normalize_style(style)
    mode = normalize_reference_mode(reference_mode)
    target, max_samples = REFERENCE_MODES[mode]

    # Samples switched off with "Use for cloning" are left out (unless that's all of them).
    samples = [s for s in samples if s.enabled] or list(samples)

    speech = [s for s in samples if normalize_style(s.style) not in NON_SPEECH_STYLES]
    pool = speech or list(samples)  # a Persona with only singing still works

    trusted = [s for s in pool if s.verdict != "mismatch" or s.confirmed]
    pool = trusted or pool

    # Weight the consistent samples: when there's enough audio that clearly
    # matches the rest, leave out samples that sound noticeably different
    # (unless the user confirmed them). One odd sample pulls an "all samples"
    # clone toward it; a real user's clone improved after deleting one.
    consistent = [s for s in pool if s.verdict != "different" or s.confirmed]
    if len(consistent) < len(pool) and sum(s.duration for s in consistent) >= MIN_CONSISTENT_SECONDS:
        pool = consistent

    def by_fit(items: list[SampleInfo]) -> list[SampleInfo]:
        return sorted(items, key=lambda s: (s.fit if s.fit is not None else 0.0, s.duration), reverse=True)

    exact = by_fit([s for s in pool if normalize_style(s.style) == wanted])
    natural = by_fit([s for s in pool if normalize_style(s.style) == DEFAULT_STYLE and s not in exact])
    others = by_fit([s for s in pool if s not in exact and s not in natural])

    chosen: list[SampleInfo] = []
    total = 0.0

    def take(items: list[SampleInfo], until: float) -> None:
        nonlocal total
        for s in items:
            if total >= until or len(chosen) >= max_samples:
                return
            chosen.append(s)
            total += s.duration

    take(exact, target)
    if mode == "focused":
        if total < MIN_SECONDS:
            take(natural, target)
    else:
        # Extended/all: fill with natural samples; with no particular style
        # asked for, every speaking style counts (Voicebox's original behavior).
        take(natural, target)
        if wanted == DEFAULT_STYLE:
            take(others, target)
    if not chosen:
        take(others, target)
    return chosen
