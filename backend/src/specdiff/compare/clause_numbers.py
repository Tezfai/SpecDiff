"""Find the numbers that someone typed before clauses and headings, such as "4.2" or "5.".

They change whenever a clause is added above, so they are names and not part of what a clause says.
A sentence can also begin with an amount, and a changed amount must never be hidden. So a number
counts only if it continues the numbers before it, in a document with several of them.
"""

import re
from collections.abc import Sequence
from dataclasses import replace

from specdiff.ingest.requirements import Requirement

MIN_NUMBERS = 3  # Fewer are no numbering that a reader could rely on.
_PART = r"\d{1,3}"
# "4 Delivery" is only a number in a heading. In a table it can be an amount.
_CLAUSE = re.compile(rf"({_PART}(?:\.{_PART}){{1,5}}[.)]?|{_PART}[.)])\s+(?=\S)")
_HEADING = re.compile(rf"({_PART}(?:\.{_PART}){{0,5}}[.)]?)\s+(?=\S)")

Number = tuple[int, ...]


def name_by_number(items: Sequence[tuple[Requirement, bool]]) -> list[Requirement]:
    """Move clause numbers from the text to the label. Each item says whether it is a heading.

    The items are a whole document in reading order.
    """
    found: dict[int, Number] = {}
    before: list[Number] = []  # The last number that counted, and the last one that could.
    for place, (item, is_heading) in enumerate(items):
        number = _read(item, is_heading)
        if number is None:
            continue
        if (max(number) <= 1 and not before) or any(_continues(x, number) for x in before):
            found[place] = number
            before = [number]
        else:
            before = [*before[:1], number]
    if len(found) < MIN_NUMBERS:
        return [item for item, _ in items]
    return [
        _name(item, is_heading) if place in found else item
        for place, (item, is_heading) in enumerate(items)
    ]


def without_number(heading: str) -> str:
    match = _HEADING.match(heading)
    return heading[match.end() :] if match else heading


def _read(item: Requirement, is_heading: bool) -> Number | None:
    pattern = _HEADING if is_heading else _CLAUSE
    match = pattern.match(item.text)
    if item.label is not None or match is None or _is_row(item.source_text):
        return None
    return tuple(int(part) for part in match[1].rstrip(".)").split("."))


def _continues(before: Number, number: Number) -> bool:
    """Whether a number can come next: 4.2 is followed by 4.2.1, 4.3, 5 or 5.1."""
    same = 0
    while same < min(len(before), len(number)) and before[same] == number[same]:
        same += 1
    if same < len(before):
        if same == len(number) or number[same] != before[same] + 1:
            return False
        same += 1
    elif len(number) != len(before) + 1:
        return False
    return max(number[same:], default=1) <= 1


def _is_row(source: str) -> bool:
    """A row of a table with more than a number and its text can hold amounts or versions."""
    return source.startswith("|") or source.count("\t") > 1


def _name(item: Requirement, is_heading: bool) -> Requirement:
    pattern = _HEADING if is_heading else _CLAUSE
    match = pattern.match(item.text)
    written = re.search(rf"{re.escape(match[1])}\s+", item.source_text) if match else None
    if match is None or written is None:
        return item
    if written.start() == 0:  # So that quotes are searched in the words only.
        cut = written.end()
        item = replace(item, source_text=item.source_text[cut:], char_start=item.char_start + cut)
    return replace(item, label=match[1].rstrip(".)"), text=item.text[match.end() :])
