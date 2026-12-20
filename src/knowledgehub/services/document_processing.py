"""Deterministic text normalization and bounded overlapping document chunking."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


_CONTROL_CHARACTERS = re.compile(r"[\u0000-\u0008\u000b\u000e-\u001f\u007f]")
_HORIZONTAL_WHITESPACE = re.compile(r"[\t ]+")
_EXCESSIVE_NEWLINES = re.compile(r"\n{3,}")
_WORD = re.compile(r"\S+")


@dataclass(frozen=True, slots=True)
class TextChunk:
    """A stable chunk with offsets into the normalized source text."""

    index: int
    text: str
    start_char: int
    end_char: int
    word_count: int


def normalize_extracted_text(value: str) -> str:
    """Normalize Unicode and whitespace without removing meaningful content.

    Form-feed page separators are retained so downstream stages can preserve
    page boundaries. The function intentionally does not remove headers,
    footers, hyphenation, punctuation, or Markdown syntax.
    """
    normalized = unicodedata.normalize("NFC", value)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    normalized = _CONTROL_CHARACTERS.sub("", normalized)
    lines = [_HORIZONTAL_WHITESPACE.sub(" ", line).strip(" \\t") for line in normalized.split("\n")]
    normalized = "\n".join(lines)
    normalized = _EXCESSIVE_NEWLINES.sub("\n\n", normalized)
    return normalized.strip(" \\t\\n")


def chunk_text(
    text: str,
    *,
    max_words: int = 220,
    overlap_words: int = 40,
) -> tuple[TextChunk, ...]:
    """Split normalized text into word-bounded chunks with deterministic overlap.

    Offsets refer to the supplied text. Page form-feed separators count as
    whitespace. A long unbroken token is kept intact rather than silently
    truncating source content.
    """
    if max_words < 1:
        raise ValueError("max_words must be positive")
    if overlap_words < 0:
        raise ValueError("overlap_words cannot be negative")
    if overlap_words >= max_words:
        raise ValueError("overlap_words must be smaller than max_words")

    matches = tuple(_WORD.finditer(text))
    if not matches:
        return ()

    chunks: list[TextChunk] = []
    start = 0
    while start < len(matches):
        end = min(start + max_words, len(matches))
        first = matches[start]
        last = matches[end - 1]
        chunks.append(
            TextChunk(
                index=len(chunks),
                text=text[first.start() : last.end()],
                start_char=first.start(),
                end_char=last.end(),
                word_count=end - start,
            )
        )
        if end == len(matches):
            break
        start = end - overlap_words

    return tuple(chunks)


__all__ = ["TextChunk", "chunk_text", "normalize_extracted_text"]
