"""Find which stored document a new file replaces, without a model.

The evidence is the share of passages that both documents have, and their names. A file name or a
title can be wrong or reused, so a name never decides alone. Two stored documents can be made from
one template, so a close second also stops a decision. The result is only a suggestion: a person
confirms it, because a stored version cannot be taken back.
"""

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePath
from typing import Literal

import numpy as np
from scipy.sparse import csr_array

from specdiff.compare.documents import Passage
from specdiff.compare.wording import content_words

# Store with every saved result. Change it whenever the same input could give another result.
RECOGNIZER_VERSION = "recognition-v2"

MAX_PASSAGES = 2_000  # Of one document. Enough to recognize it, and limits the work.
MAX_TITLE = 100  # Characters. A longer first line is not a title.

Decision = Literal["match", "unsure", "new"]

_NAME_WORD = re.compile(r"[^\W_]+")
# Words in a name that tell versions of one document apart, not documents, or say nothing. Not "a",
# because of "building A".
_IGNORED_WORDS = frozenset(
    "v ver version rev revision release r draft final new old copy updated update latest approved "
    "signed renewal and of the for to in with".split()
)
_VERSION_NUMBER = re.compile(r"(?:v|r|rev)\d+|(?:19|20)\d\d")  # "v2" or a year.


@dataclass(frozen=True, slots=True)
class Limits:
    """Chosen on evals/library/dev.txt. Measure again after any change."""

    alike: float = 0.5  # Shared words that make two passages counterparts.
    accept: float = 0.45  # Shared passages that make two documents versions of one.
    reject: float = 0.15  # Below this, a document is not even mentioned.
    margin: float = 0.10  # How much better than the second the first must be.
    same_name: float = 0.6  # Shared words that make two names the same.


@dataclass(frozen=True, slots=True)
class Sheet:
    """What is needed to recognize a document. It depends only on the file and its name."""

    title: str | None
    passages: Mapping[frozenset[str], int]  # The words of each passage, and how often it occurs.
    title_words: frozenset[str]
    file_words: frozenset[str]  # Of the file name.


@dataclass(frozen=True, slots=True)
class Candidate:
    place: int  # In the list of stored documents.
    score: float  # For ordering and limits. It is not a probability.
    shared: int  # Passages of the new file that the stored document has too, or nearly.
    total: int  # Passages of the new file.
    same_name: bool


@dataclass(frozen=True, slots=True)
class Recognition:
    decision: Decision  # `match` and `unsure` concern the first candidate.
    candidates: tuple[Candidate, ...]  # Best first.


def read_sheet(passages: Sequence[Passage], filename: str | None) -> Sheet:
    title = next((x.item.text for x in passages if x.kind == "heading"), None)
    if title is None and passages and len(passages[0].item.text) <= MAX_TITLE:
        title = passages[0].item.text
    counts: Counter[frozenset[str]] = Counter()
    for passage in passages:
        words = content_words(passage.item.text)
        if words and passage.kind != "heading" and passage.item.text != title:
            counts[words] += 1
    kept = dict(list(counts.items())[:MAX_PASSAGES])
    return Sheet(title, kept, _name_words(title or ""), _name_words(PurePath(filename or "").stem))


def recognize(new: Sheet, stored: Sequence[Sheet], limits: Limits | None = None) -> Recognition:
    limits = limits or Limits()
    rarity = _rarity([new, *stored])
    names = _name_rarity([new, *stored])
    candidates = []
    for place, sheet in enumerate(stored):
        shared_new, shared_old, count = _shared(new, sheet, rarity, limits.alike)
        total = new.passages, sheet.passages
        weight = sum(sum(side.values()) for side in total)
        score = (shared_new + shared_old) / weight if weight else 0.0
        same_name = _same_name(new, sheet, names, limits.same_name)
        if score >= limits.reject:
            passages = sum(new.passages.values())
            candidates.append(Candidate(place, round(score, 6), count, passages, same_name))
    # Between equals, the name decides the order, and never more than that.
    candidates.sort(key=lambda item: (-item.score - limits.margin * item.same_name, item.place))
    if not candidates:
        return Recognition("new", ())

    first, *others = candidates
    rival = max((item.score for item in others if item.same_name >= first.same_name), default=0.0)
    is_clear = (
        first.score >= limits.accept and first.same_name and first.score - rival >= limits.margin
    )
    return Recognition("match" if is_clear else "unsure", tuple(candidates))


def _shared(
    new: Sheet, old: Sheet, rarity: Mapping[str, float], alike: float
) -> tuple[float, float, int]:
    """How much of each document the other has too, and how many of the new passages that is."""
    if not new.passages or not old.passages:
        return 0.0, 0.0, 0
    sides = list(new.passages), list(old.passages)
    columns = {word: number for number, word in enumerate(sorted({w for p in sides[0] for w in p}))}
    common = (_matrix(sides[0], columns, rarity) @ _matrix(sides[1], columns, rarity).T).toarray()
    weights = [
        np.array([sum(rarity[word] for word in sorted(passage)) for passage in side])
        for side in sides
    ]
    likeness = 2 * common / (weights[0][:, None] + weights[1][None, :])
    likeness[likeness < alike] = 0
    counts = [np.array(list(sheet.passages.values())) for sheet in (new, old)]
    best = likeness.max(axis=1), likeness.max(axis=0)
    return (
        float(np.minimum(best[0], 1) @ counts[0]),
        float(np.minimum(best[1], 1) @ counts[1]),
        int(counts[0][best[0] > 0].sum()),
    )


def _matrix(
    passages: Sequence[frozenset[str]], columns: Mapping[str, int], rarity: Mapping[str, float]
) -> csr_array:
    cells = [(row, word) for row, words in enumerate(passages) for word in words if word in columns]
    data = np.array([math.sqrt(rarity[word]) for _, word in cells], dtype=np.float64)
    rows = np.array([row for row, _ in cells], dtype=np.int64)
    places = np.array([columns[word] for _, word in cells], dtype=np.int64)
    return csr_array((data, (rows, places)), shape=(len(passages), len(columns)))


def _rarity(sheets: Iterable[Sheet]) -> dict[str, float]:
    """Words in many documents say little. Repeats inside one document do not matter."""
    documents = [frozenset(word for words in sheet.passages for word in words) for sheet in sheets]
    counts = Counter(word for words in documents for word in words)
    return {word: math.log(1 + len(documents) / count) for word, count in counts.items()}


def _name_words(name: str) -> frozenset[str]:
    """Numbers count, as in "apartment 7", but not words and numbers that only name a version."""
    words = (word.lower() for word in _NAME_WORD.findall(name))
    return frozenset(
        word for word in words if word not in _IGNORED_WORDS and not _VERSION_NUMBER.fullmatch(word)
    )


def _name_rarity(sheets: Iterable[Sheet]) -> dict[str, float]:
    names = [sheet.title_words | sheet.file_words for sheet in sheets]
    counts = Counter(word for words in names for word in words)
    return {word: math.log(1 + len(names) / count) for word, count in counts.items()}


def _same_name(new: Sheet, old: Sheet, rarity: Mapping[str, float], least: float) -> bool:
    """Whether the names can belong to one document.

    A name may gain or lose words. If each has a word that the other lacks, such as "Lease for
    apartment 7" and "apartment 15", they are different. Titles decide, because file names are
    often reused. File names only help if a document has no title.
    """

    def weight(words: Iterable[str]) -> float:
        return sum(rarity[word] for word in sorted(words))

    def fits(first: frozenset[str], second: frozenset[str]) -> bool:
        if not (first and second and (first <= second or second <= first)):
            return False
        return 2 * weight(first & second) / (weight(first) + weight(second)) >= least

    if new.title_words and old.title_words:
        return fits(new.title_words, old.title_words)
    sides = [[sheet.title_words, sheet.file_words] for sheet in (new, old)]
    return any(fits(first, second) for first in sides[0] for second in sides[1])
