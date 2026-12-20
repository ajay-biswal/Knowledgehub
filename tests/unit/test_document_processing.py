"""Normalization and chunking regression tests."""

import pytest

from knowledgehub.services.document_processing import chunk_text, normalize_extracted_text


def test_normalization_preserves_meaningful_text_and_page_separators() -> None:
    value = "  Cafe\u0301\t handbook  \r\n\r\n\r\nPage two\x00\f  "
    normalized = normalize_extracted_text(value)

    assert normalized == "Café handbook\n\nPage two\f"
    assert "\x00" not in normalized


def test_normalization_is_idempotent() -> None:
    value = "Heading\t one\r\n\r\nBody text"
    normalized = normalize_extracted_text(value)

    assert normalize_extracted_text(normalized) == normalized


def test_chunking_respects_word_limit_and_overlap() -> None:
    words = [f"word-{index}" for index in range(11)]
    chunks = chunk_text(" ".join(words), max_words=5, overlap_words=2)

    assert [chunk.word_count for chunk in chunks] == [5, 5, 3]
    assert chunks[0].text.split()[-2:] == chunks[1].text.split()[:2]
    assert chunks[1].text.split()[-2:] == chunks[2].text.split()[:2]
    assert [chunk.index for chunk in chunks] == [0, 1, 2]


def test_chunk_offsets_reference_original_text() -> None:
    text = "alpha beta gamma delta"
    chunks = chunk_text(text, max_words=2, overlap_words=0)

    assert text[chunks[0].start_char : chunks[0].end_char] == "alpha beta"
    assert text[chunks[1].start_char : chunks[1].end_char] == "gamma delta"


def test_empty_text_returns_no_chunks() -> None:
    assert chunk_text(" \n\f ") == ()


@pytest.mark.parametrize(
    ("max_words", "overlap_words"),
    [(0, 0), (5, -1), (5, 5)],
)
def test_invalid_chunk_configuration_is_rejected(max_words: int, overlap_words: int) -> None:
    with pytest.raises(ValueError):
        chunk_text("some text", max_words=max_words, overlap_words=overlap_words)
