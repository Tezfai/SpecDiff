"""Compare the exact wording of requirements: equal texts, and the words that differ."""

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from specdiff.compare.quantities import TIME_UNITS, singular
from specdiff.ingest.requirements import Requirement

# Limits the work for one comparison of documents built to be slow. Ordinary ones use under 1%.
MAX_WORD_COMPARISONS = 20_000_000

_WORD = re.compile(r"\w+(?:[.,:]\w+)*|\s+|[^\w\s]")


@dataclass(frozen=True, slots=True)
class Part:
    text: str
    changed: bool


Marked = tuple[tuple[Part, ...], tuple[Part, ...]]


class WordMarker:
    """Marks the words that differ in many pairs, within one limit for all of them."""

    def __init__(self) -> None:
        self.budget = MAX_WORD_COMPARISONS

    def mark(self, old: str, new: str) -> Marked | None:
        """Return None if the texts are too long for the work that is left."""
        cost = len(_WORD.findall(old)) * len(_WORD.findall(new))
        if cost > self.budget:
            return None
        self.budget -= cost
        return compare_words(old, new)


def compare_words(old: str, new: str) -> Marked:
    """Mark the words that differ. The parts of each side join to exactly the given text."""
    before, after = _WORD.findall(old), _WORD.findall(new)
    changes: list[tuple[bool, str, str]] = []
    matcher = SequenceMatcher(None, before, after, autojunk=False)
    for kind, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        old_text = "".join(before[old_start:old_end])
        new_text = "".join(after[new_start:new_end])
        changes.append((kind != "equal", old_text, new_text))

    sides: tuple[list[Part], list[Part]] = ([], [])
    for index, (changed, *texts) in enumerate(changes):
        # Show "60 minutes" as one change, not as two changes around an unchanged space.
        is_gap = 0 < index < len(changes) - 1 and not texts[0].strip()
        for side, text in zip(sides, texts, strict=True):
            if not text:
                continue
            if side and side[-1].changed == (changed or is_gap):
                side[-1] = Part(side[-1].text + text, changed or is_gap)
            else:
                side.append(Part(text, changed or is_gap))
    return tuple(sides[0]), tuple(sides[1])


def pair_equal_text(old: Sequence[Requirement], new: Sequence[Requirement]) -> dict[int, int]:
    """Map old positions to new ones with the same text.

    If a text is repeated, prefer the copy with the same label, then the first one left.
    """
    partners: dict[int, int] = {}
    taken: set[int] = set()
    for use_label in (True, False):
        waiting: dict[tuple[str, str | None], list[int]] = defaultdict(list)
        for position in range(len(new) - 1, -1, -1):
            if position not in taken:
                item = new[position]
                waiting[item.text, item.label if use_label else None].append(position)
        for position, item in enumerate(old):
            if position in partners:
                continue
            if candidates := waiting.get((item.text, item.label if use_label else None)):
                partners[position] = candidates.pop()
                taken.add(partners[position])
    return partners


_TERM = re.compile(r"[^\W_]+")
# Words that say little about what a requirement is about, including the obligation words: how
# strong a requirement is may change without making it another requirement.
_IGNORED = frozenset(
    "a all an and any are as at be been being but by can could do does each every for from had has "
    "have if in into is it its may must need no not of on or our per recommended required shall "
    "should so such than that the their them then there these they this those to up was were when "
    "which while who will with would".split()
)
_ENDINGS = ("ing", "ed", "es", "s", "e")


def content_words(text: str) -> frozenset[str]:
    """The words of a text, without amounts of time: "60 minutes" and "1 hour" share no word."""
    return frozenset(
        _stem(word)
        for word in _TERM.findall(text.lower())
        if word not in _IGNORED and not word.isdigit() and singular(word) not in TIME_UNITS
    )


def _stem(word: str) -> str:
    """Join the common English forms of a word: log, logs, logged, logging."""
    if len(word) > 4 and word.endswith(("ies", "ied")):
        return word[:-3] + "y"
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 3 and not word.endswith("ss"):
            word = word[: -len(ending)]
            if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "aeiouls":
                word = word[:-1]
            break
    return word
