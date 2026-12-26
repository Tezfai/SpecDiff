"""Work out what to look for in code, tests and documents after a requirement changed.

Files that need work usually still have the earlier value, so that is what to look for. They write
it in other ways: `60 minutes` can be `3600`, `1h` or `one hour`.
"""

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Literal

from specdiff.compare.quantities import Quantity, find_quantities, singular
from specdiff.compare.wording import _IGNORED, content_words

CLUES_VERSION = "clues-v1"

MAX_WORDS = 60  # A longer text says little more about what to look for.
MAX_AMOUNTS = 8


@dataclass(frozen=True, slots=True)
class Clue:
    """One thing to look for. `query` is a PostgreSQL text query made of plain words only."""

    kind: Literal["word", "amount", "number"]
    text: str  # As the requirement has it, for people.
    query: str
    weight: float = 1.0  # Before its rarity.


SUBJECT_WEIGHT = 0.5  # Of a word that only the title or the heading has. Not measured.

_WORD = re.compile(r"[^\W\d_]+")
# The search never finds these very common words, so they are not named as looked for either.
_COMMON = frozenset(
    "about above after again against because before below between both during few further here how "
    "just more most only other out over own same some through too under until very what where who "
    "why you your".split()
)
_NUMBER = re.compile(r"\d[\d.,]*(?<![.,])")
_NAMES = "one two three four five six seven eight nine ten eleven twelve".split()
# Names of units as code and people write them, and how many seconds each has. The search treats
# one and many alike: minute, minutes.
_DURATIONS: tuple[tuple[float, tuple[str, ...]], ...] = (
    (0.001, ("milliseconds", "millis", "ms")),
    (1, ("seconds", "sec", "s")),
    (60, ("minutes", "min", "m")),
    (3_600, ("hours", "hrs", "h")),
    (86_400, ("days", "d")),
    (604_800, ("weeks", "w")),
    # Only for searching. A month has no fixed length, but people write 90 days as three months.
    (2_592_000, ("months",)),
    (31_536_000, ("years", "y")),
)
_MONTH_SECONDS, _YEAR_SECONDS = 2_592_000, 31_536_000
_SCALED = {"kg": (1_000, "g"), "kilogram": (1_000, "g"), "km": (1_000, "m")}
_MONEY = frozenset({"euro", "dollar", "pound"})
_PLAIN_FROM = 100  # From here on, a number alone is telling enough to look for in other units.


def find_clues(
    old: Sequence[str],
    new: Sequence[str],
    subjects: Sequence[str] = (),
) -> tuple[Clue, ...]:
    """`old` and `new` are the texts of both sides. `subjects` are their titles or headings."""
    before, after = "\n".join(old), "\n".join(new)
    clues: list[Clue] = []
    seen: set[str] = set()  # Forms of one word are one clue: session, sessions.
    for texts, weight in ((f"{before}\n{after}", 1.0), ("\n".join(subjects), SUBJECT_WEIGHT)):
        for match in _WORD.finditer(texts):
            word = match[0].lower()
            stems = content_words(word) - seen
            if not stems or word in _COMMON or word == "times" or len(word) < 2:
                continue
            seen |= stems
            clues.append(Clue("word", match[0], f"'{word}'", weight))
    del clues[MAX_WORDS:]

    source = before if old else after
    amounts = [item for item in find_quantities(source) if item.kind != "date"]
    known: set[Quantity] = set()
    for amount in amounts:
        if amount in known or len(known) == MAX_AMOUNTS:
            continue
        known.add(amount)
        text = " ".join(source[amount.start : amount.end].split())
        strong, weak = _forms(amount, text)
        if strong:
            clues.append(Clue("amount", text, " | ".join(strong)))
        if weak:
            number = _NUMBER.search(text)
            shown = number[0] if number else text.split()[0]
            clues.append(Clue("number", shown, " | ".join(weak)))
    return tuple(clues)


def subject_of(clue: Clue) -> str:
    """The same for an amount and for its bare number, because they are one clue."""
    return clue.text.split()[0].lower()


def names_of(clues: Iterable[Clue]) -> tuple[str, ...]:
    """Name each clue once. An amount comes before its bare number, so its unit is kept."""
    names: dict[str, str] = {}
    for clue in clues:
        names.setdefault(subject_of(clue), clue.text)
    return tuple(names.values())


def _forms(amount: Quantity, written: str) -> tuple[list[str], list[str]]:
    """Ways to write an amount: with its unit or telling by itself, and the bare number."""
    strong: list[str] = []
    weak: list[str] = []
    for value in (amount.value, amount.high):
        if value is None:
            continue
        for number, units in _in_units(amount.kind, value):
            for name in _numbers(number):
                for unit in units:
                    strong.append(f"{name}<->{unit}")  # 60 minutes, 60m
                    if len(unit) > 1:  # Else `m = 60` would do, where m can be anything.
                        # minutes = 60, 60 * time.Minute
                        strong += [f"{unit}<->{name}", f"{name}<2>{unit}"]
            if number >= _PLAIN_FROM:
                strong += _numbers(number)
            elif not units or _is_written(units[0], written):
                weak += [name for name in _numbers(number) if name != "one"]  # "one of them"
    return list(dict.fromkeys(strong)), list(dict.fromkeys(weak))


def _is_written(unit: str, written: str) -> bool:
    """Whether a small number can be looked for alone: only with the unit of the requirement."""
    return unit == "cents" or singular(unit) in map(singular, _WORD.findall(written.lower()))


def _in_units(kind: str, value: float) -> Iterator[tuple[float, tuple[str, ...]]]:
    if kind in ("duration", "month"):
        seconds = value
        if kind == "month":
            seconds = value / 12 * _YEAR_SECONDS if value % 12 == 0 else value * _MONTH_SECONDS
            yield value, ("months",)
        for size, units in _DURATIONS:
            number = seconds / size
            if number >= 1 and abs(number * 2 - round(number * 2)) < 1e-9:
                yield number, units
    elif kind in _MONEY:
        yield value, (kind, {"euro": "eur", "dollar": "usd", "pound": "gbp"}[kind])
        yield value * 100, ("cents",)
    elif kind == "percent":
        yield value, ("percent",)
        yield value / 100, ()
    elif kind in ("count", "time"):  # 3 times
        yield value, ()
    else:
        words = _WORD.findall(kind)
        yield value, ((words[-1],) if words and words[-1] not in _IGNORED else ())
        if kind in _SCALED:
            factor, unit = _SCALED[kind]
            yield value * factor, (unit,)


def _numbers(value: float) -> list[str]:
    """A number as words of a text query. The search splits 4.5 into 4 and 5, so this does too."""
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    names = ["<->".join(text.split("."))]
    if value == int(value) and 1 <= value <= len(_NAMES):
        names.append(_NAMES[int(value) - 1])
        if value == 2:
            names.append("twice")
    return names
