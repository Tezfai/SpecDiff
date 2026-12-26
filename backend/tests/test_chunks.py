import random

import pytest

from specdiff.ingest.chunks import MAX_CHUNK_CHARS, MAX_CHUNK_LINES, Chunk, chunk_text


def check(text: str) -> tuple[Chunk, ...]:
    """Chunk and check the rules every result must obey."""
    chunks = chunk_text(text)
    assert "".join(chunk.text for chunk in chunks) == text, "nothing is lost, added or repeated"
    position, line = 0, 1
    for chunk in chunks:
        assert chunk.char_start == position
        assert text[chunk.char_start : chunk.char_end] == chunk.text
        assert 0 < len(chunk.text) <= MAX_CHUNK_CHARS
        assert chunk.line_start == line
        assert chunk.line_end - chunk.line_start < MAX_CHUNK_LINES
        breaks = chunk.text.replace("\r\n", "\n").replace("\r", "\n").count("\n")
        ends_line = chunk.text.endswith(("\n", "\r"))
        assert chunk.line_end == chunk.line_start + breaks - ends_line
        position, line = chunk.char_end, chunk.line_start + breaks
    return chunks


def test_empty_file_has_no_chunks() -> None:
    assert check("") == ()


def test_short_file_is_one_chunk() -> None:
    (chunk,) = check("a\nb\n")
    assert (chunk.line_start, chunk.line_end) == (1, 2)


def test_long_file_prefers_to_break_at_a_blank_line() -> None:
    first = "".join(f"line {number}\n" for number in range(30))
    chunks = check(first + "\n" + "x\n" * 30)
    assert [chunk.line_start for chunk in chunks] == [1, 32]


def test_file_without_blank_lines_is_still_split() -> None:
    assert len(check("x\n" * (MAX_CHUNK_LINES * 2 + 1))) == 3


def test_very_long_line_is_split_but_keeps_its_line_number() -> None:
    chunks = check("first\n" + "x" * (MAX_CHUNK_CHARS * 2 + 5) + "\nlast\n")
    assert {chunk.line_start for chunk in chunks if set(chunk.text) == {"x"}} == {2}


@pytest.mark.parametrize("seed", range(5))
def test_random_text(seed: int) -> None:
    source = random.Random(seed)  # noqa: S311 - test data, not security
    pieces = ["a", "\n", "\r\n", "\r", "\n\n", "é🔐", "\u2028", "x" * 900, "word " * 30]
    for _ in range(60):
        check("".join(source.choices(pieces, k=source.randint(0, 200))))
