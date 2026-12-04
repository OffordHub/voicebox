"""Spoken-form text normalization (numbers, money, dates, times, abbreviations)."""

import numpy as np
import pytest

from backend.utils import chunked_tts
from backend.utils.text_normalize import normalize_text_for_speech as norm


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "My appointment is on March 3rd, 2027, at 4:15 PM.",
            "My appointment is on March third, twenty twenty-seven, at four fifteen PM.",
        ),
        (
            "The total was $1,250.99, up 18.5% vs. last year.",
            "The total was one thousand two hundred fifty dollars and ninety-nine cents, "
            "up eighteen point five percent versus last year.",
        ),
        (
            "Dr. Smith lives at 421 Elm St. since 1998.",
            "Doctor Smith lives at four hundred twenty-one Elm Street since nineteen ninety-eight.",
        ),
        ("We made $2.5 million.", "We made two point five million dollars."),
        ("It cost $1.", "It cost one dollar."),
        ("Back in the 1990s.", "Back in the nineteen nineties."),
        ("Due 3/15/2027.", "Due March fifteenth, twenty twenty-seven."),
        ("Meet at 9:30 a.m. tomorrow.", "Meet at nine thirty AM tomorrow."),
        ("Done by 5 p.m. Then rest.", "Done by five PM. Then rest."),
        ("Leaves at 7:05pm", "Leaves at seven oh five PM"),
        ("See you at 12:00.", "See you at twelve o'clock."),
        ("The 101st try.", "The one hundred first try."),
        ("Bread & butter, e.g. toast.", "Bread and butter, for example toast."),
        ("Pay £3.50 or €10.", "Pay three pounds and fifty pence or ten euros."),
    ],
)
def test_english_spoken_forms(text, expected):
    assert norm(text, "en") == expected


def test_plain_text_is_unchanged():
    text = "Hello there, this has no numbers at all."
    assert norm(text, "en") == text


def test_bracket_tags_are_preserved():
    assert norm("[laugh] That cost $5 [sigh]", "en") == "[laugh] That cost five dollars [sigh]"
    assert norm("Keep [tag 2] as is, but 3 apples.", "en") == "Keep [tag 2] as is, but three apples."


@pytest.mark.parametrize("language", ["fr", "de", "zh", "ja"])
def test_non_english_passes_through(language):
    text = "Il coûte 25 € le 3 mars."
    assert norm(text, language) == text


def test_empty_and_none_language():
    assert norm("", "en") == ""
    assert norm("Room 4", None) == "Room four"
    assert norm("Room 4", "en-US") == "Room four"


class _RecordingBackend:
    def __init__(self):
        self.texts = []

    async def generate(self, text, voice_prompt, language, seed, instruct):
        self.texts.append(text)
        return np.zeros(100, dtype=np.float32), 1000


async def test_generate_chunked_normalizes_when_enabled():
    backend = _RecordingBackend()
    await chunked_tts.generate_chunked(backend, "It costs $5.", {}, normalize_text=True)
    assert backend.texts == ["It costs five dollars."]


async def test_generate_chunked_skips_when_disabled():
    backend = _RecordingBackend()
    await chunked_tts.generate_chunked(backend, "It costs $5.", {}, normalize_text=False)
    assert backend.texts == ["It costs $5."]


async def test_generate_chunked_uses_setting_by_default(monkeypatch):
    monkeypatch.setattr(chunked_tts, "_text_normalization_enabled", lambda: False)
    backend = _RecordingBackend()
    await chunked_tts.generate_chunked(backend, "It costs $5.", {})
    assert backend.texts == ["It costs $5."]

    monkeypatch.setattr(chunked_tts, "_text_normalization_enabled", lambda: True)
    backend = _RecordingBackend()
    await chunked_tts.generate_chunked(backend, "It costs $5.", {})
    assert backend.texts == ["It costs five dollars."]


async def test_generate_chunked_for_engine_forwards_flag():
    backend = _RecordingBackend()
    await chunked_tts.generate_chunked_for_engine(
        backend, "Room 7", {}, engine="chatterbox", normalize_text=True
    )
    assert backend.texts == ["Room seven"]
