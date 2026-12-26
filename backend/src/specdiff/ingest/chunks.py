"""Cut a text file into small pieces that can be searched and cited by line."""

import re
from dataclasses import dataclass

MAX_CHUNK_LINES = 40
MAX_CHUNK_CHARS = 4_000
_MIN_LINES_BEFORE_BLANK = 10

_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+")


@dataclass(frozen=True, slots=True)
class Chunk:
    """Characters [char_start, char_end) of the file. Lines start at 1 and include both ends."""

    text: str
    char_start: int
    char_end: int
    line_start: int
    line_end: int


def chunk_text(text: str) -> tuple[Chunk, ...]:
    """Split text into consecutive chunks. Joining them gives back exactly the same text.

    A chunk ends after a blank line where possible, so related lines tend to stay together. Only a
    line longer than MAX_CHUNK_CHARS is cut in the middle.
    """
    pieces = _pieces(text)
    chunks = []
    first, offset = 0, 0
    while first < len(pieces):
        end, size = first, 0
        while (
            end < len(pieces)
            and pieces[end][0] - pieces[first][0] < MAX_CHUNK_LINES
            and size + len(pieces[end][1]) <= MAX_CHUNK_CHARS
        ):
            size += len(pieces[end][1])
            end += 1
        if end < len(pieces):
            earliest = first + _MIN_LINES_BEFORE_BLANK
            blanks = (
                index for index in range(end, earliest, -1) if not pieces[index - 1][1].strip()
            )
            end = next(blanks, end)

        content = "".join(piece for _, piece in pieces[first:end])
        chunks.append(
            Chunk(content, offset, offset + len(content), pieces[first][0], pieces[end - 1][0])
        )
        first, offset = end, offset + len(content)
    return tuple(chunks)


def _pieces(text: str) -> list[tuple[int, str]]:
    """Return (line number, text) for each line, with very long lines cut up."""
    pieces = []
    for number, match in enumerate(_LINE.finditer(text), start=1):
        line = match[0]
        while len(line) > MAX_CHUNK_CHARS:
            cut = MAX_CHUNK_CHARS
            if line[cut - 1 : cut + 1] == "\r\n":  # Never separate the two halves of a line ending.
                cut -= 1
            pieces.append((number, line[:cut]))
            line = line[cut:]
        pieces.append((number, line))
    return pieces
