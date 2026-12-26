"""Find the exact words of a requirement in its original document."""

import re
from dataclasses import dataclass

from specdiff.ingest.requirements import Requirement

_BREAK = re.compile(r"\r\n|\r|\n")
_MARKUP = r"[\s*_`~>|\\]*"


@dataclass(frozen=True, slots=True)
class Quote:
    """Exact words of one version and their place in the document.

    If the exact place is unclear, such as inside a link, the span is the whole requirement.
    """

    text: str
    char_start: int
    char_end: int
    line_start: int
    line_end: int


def find_quote(item: Requirement, words: str) -> Quote | None:
    """Find words that someone claims a requirement contains. None if it does not."""
    words = " ".join(words.split())
    if not re.search(r"\w", words):
        return None
    match = re.search(rf"(?<!\w){re.escape(words)}(?!\w)", item.text)
    return quote_place(item, *match.span()) if match else None


def quote_place(item: Requirement, start: int, end: int) -> Quote:
    """Find in the original document what stands at a place in the cleaned text."""
    text = item.text[start:end]
    # In the original, line breaks and emphasis can stand between the words.
    pieces = [re.escape(piece) for piece in re.findall(r"\w+|[^\w\s]", text)]
    pattern = re.compile(rf"(?<![^\W_]){_MARKUP.join(pieces)}(?![^\W_])")
    places = [match.start() for match in pattern.finditer(item.text)]
    hits = [match.span() for match in pattern.finditer(item.source_text)]
    if len(places) != len(hits) or start not in places:
        return Quote(text, item.char_start, item.char_end, item.line_start, item.line_end)
    first, last = hits[places.index(start)]
    line = item.line_start + len(_BREAK.findall(item.source_text[:first]))
    return Quote(
        text,
        item.char_start + first,
        item.char_start + last,
        line,
        line + len(_BREAK.findall(item.source_text[first:last])),
    )
