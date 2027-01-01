"""Recognize words that were added to an otherwise equal sentence: a condition, a detail or a part
of a list.

Each function gets the tokens of the shorter and of the longer sentence, so words that were removed
are found by swapping the two versions.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from specdiff.compare.sentences import CONDITIONS, EXCEPTIONS, Amount, Token
from specdiff.compare.terms import is_detail
from specdiff.compare.wording import content_words

_CONJUNCTIONS = frozenset({"and", "or"})
_SEPARATORS = _CONJUNCTIONS | {","}
# "Accepted only with approval" limits what "accepted" allows.
_AFTER_ONLY = frozenset("with by to for on in at from through via under upon".split())
_PERMISSIONS = frozenset(
    "approval agreement consent permission authorization authorisation".split()
)
# These add no part of their own, or need a reader: "and so on", "and then", "and not cash".
_UNCLEAR = frozenset(
    "not no so on etc like similar such other others then therefore thus hence accordingly that "
    "which who whose because if vice versa more less further also".split()
)
# Words that are often written together for one thing. Adding one of them may change nothing.
_ALIKE = tuple(
    content_words(words)
    for words in (
        "terms conditions provisions",
        "laws rules regulations legislation statutes",
        "staff employees personnel workers workforce",
        "delete erase destroy remove purge",
        "null void",
        "safe secure",
        "clear concise",
        "agreement contract",
        "supplier vendor provider seller",
        "buyer purchaser",
        "customer client",
        "software application program",
        "goods products items",
        "keep retain store hold",
        "each every",
        "fees charges costs expenses",
        "rights titles interests",
        "repair fix",
        "monitor track",
        "begin start commence",
        "end stop terminate",
    )
)
_ONLY = frozenset("only exclusively solely just alone".split())
_MAX_PLACES = 20  # Repeated words allow many places. This limits the work for hostile texts.


@dataclass(frozen=True, slots=True)
class Item:
    added: list[Token]
    # Commas and conjunctions that changed only because the list became longer.
    long_separators: list[Token]
    short_separators: list[Token]


def added_clause(
    short: Sequence[Token], long: Sequence[Token]
) -> tuple[Literal["condition", "exception"], list[Token]] | None:
    """The condition or exception that makes the short sentence into the long one, if any."""
    short = [token for token in short if token.key != (",",)]
    long = [token for token in long if token.key != (",",)]
    extra = len(long) - len(short)
    if extra < 2:
        return None
    for place in _places(short, long):
        clause = long[place : place + extra]
        words = [str(token.key[0]) for token in clause]
        if words[0] == "only":
            words.pop(0)
            if words[0] in _AFTER_ONLY and len(words) > 1:
                return "condition", clause
        if words[0] in EXCEPTIONS:
            return "exception", clause
        if words[0] in CONDITIONS or (words[0] == "without" and _PERMISSIONS & set(words)):
            return "condition", clause
    return None


def added_only(short: Sequence[Token], long: Sequence[Token]) -> list[Token] | None:
    """A single "only" that makes the short sentence into the long one: "may only be used by"."""
    if len(long) != len(short) + 1 or not _ONLY.isdisjoint(x.key[0] for x in short):
        return None
    for place in _places(short, long):
        token, after = long[place], long[place + 1 : place + 2]
        if token.key != ("only",) or not after:
            continue
        # "Only one" often just stresses the number, and "not only" allows more.
        is_number = isinstance(after[0], Amount) or after[0].key[0] in ("one", "few", "some")
        if not is_number and (place == 0 or long[place - 1].key != ("not",)):
            return [token]
    return None


def added_detail(
    short: Sequence[Token], long: Sequence[Token], known: frozenset[str]
) -> list[Token] | None:
    """Who must do it, or that it must be written, if only the long sentence says so."""
    extra = len(long) - len(short)
    if extra < 1:
        return None
    for place in _places(short, long):
        added = long[place : place + extra]
        if is_detail(added, long[place + extra :], known):
            return list(added)
    return None


def added_item(short: Sequence[Token], long: Sequence[Token], known: frozenset[str]) -> Item | None:
    """The part of a list that makes the short sentence into the long one, if any.

    `known` are the words of the whole shorter version. What it says elsewhere was not added.
    """
    before, after = _Listed(short), _Listed(long)
    extra = len(after.words) - len(before.words)
    if extra < 1 or not before.conjunctions <= after.conjunctions:
        return None
    for place in _places(before.words, after.words):
        end = place + extra
        added = list(long[after.at[place] : after.at[end - 1] + 1])
        left, right, gap = after.gaps[place], after.gaps[end], before.gaps[place]
        if not _is_item(added, left, right, gap) or not _is_new(added, before, known):
            continue
        long_separators, short_separators = [*left, *right], list(gap)
        later_gaps = after.gaps[:place] + after.gaps[end:]
        for n, (x, y) in enumerate(zip(before.gaps, later_gaps, strict=True)):
            # "A and B" became "A, B and C".
            if n != place and len(x) == len(y) == 1 and (",",) in (x[0].key, y[0].key):
                short_separators += x
                long_separators += y
        return Item(added, long_separators, short_separators)
    return None


class _Listed:
    """A sentence without commas and conjunctions, and what stood in each gap between its words."""

    def __init__(self, tokens: Sequence[Token]) -> None:
        self.words: list[Token] = []
        self.at: list[int] = []
        self.gaps: list[list[Token]] = [[]]
        for n, token in enumerate(tokens):
            if token.key[0] in _SEPARATORS:
                self.gaps[-1].append(token)
            else:
                self.words.append(token)
                self.at.append(n)
                self.gaps.append([])
        self.conjunctions = {x.key[0] for gap in self.gaps for x in gap} & _CONJUNCTIONS


def _is_item(
    added: Sequence[Token], left: Sequence[Token], right: Sequence[Token], gap: Sequence[Token]
) -> bool:
    """Whether commas and conjunctions show that these words are a part of their own."""
    if bool(left) + bool(right) != bool(gap) + 1:
        return False  # In "paper and brown glass", "brown" belongs to "glass".
    before, inside, after = ({x.key[0] for x in tokens} for tokens in (left, added, right))
    if "," in after:
        return False  # ", the head of security," and ", or minimum number," can explain a word.
    return bool(_CONJUNCTIONS & (before | after | (inside if before else set())))


def _is_new(added: Sequence[Token], before: _Listed, known: frozenset[str]) -> bool:
    keys = [str(x.key[0]) for x in added if not isinstance(x, Amount) and x.key != (",",)]
    if any(x.modal for x in added) or not all(key.replace("'", "").isalnum() for key in keys):
        return False
    if not _UNCLEAR.isdisjoint(key.lower() for key in keys):
        return False
    words = content_words(" ".join(keys))
    if not words or len(words & known) * 2 >= len(words):
        return False
    here = content_words(" ".join(str(x.key[0]) for x in before.words))
    return not any(words & alike and here & alike for alike in _ALIKE)


def _places(short: Sequence[Token], long: Sequence[Token]) -> range:
    """Where the extra words can begin, so that the long sentence without them is the short one."""
    a, b = [x.mask for x in short], [x.mask for x in long]
    prefix = 0
    while prefix < len(a) and a[prefix] == b[prefix]:
        prefix += 1
    suffix = 0
    while suffix < len(a) and a[-1 - suffix] == b[-1 - suffix]:
        suffix += 1
    return range(len(a) - suffix, prefix + 1)[:_MAX_PLACES]
