"""Find numbers with their units, in a form where equal amounts compare equal."""

import re
from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True, slots=True)
class Quantity:
    """An amount, or a range if `high` is set. Its place in the text does not affect equality.

    `kind` is "duration" (in seconds), "date" (in days), a unit such as "euro", or "count" if no
    unit is clear.
    """

    kind: str
    value: float
    high: float | None = None
    start: int = field(default=0, compare=False)
    end: int = field(default=0, compare=False)


_SECONDS = {
    "millisecond": 0.001,
    "ms": 0.001,
    "second": 1,
    "sec": 1,
    "s": 1,
    "minute": 60,
    "min": 60,
    "hour": 3_600,
    "h": 3_600,
    "day": 86_400,
    "week": 604_800,
}
# Months and years have no fixed number of days, so they stay apart from other durations.
_MONTHS = {"month": 1, "year": 12}
TIME_UNITS = frozenset(_SECONDS) | frozenset(_MONTHS)
_SYMBOLS = {"%": "percent", "€": "euro", "$": "dollar", "£": "pound"}
NUMBER_WORDS = {
    word: value
    for value, word in enumerate(
        "one two three four five six seven eight nine ten eleven twelve".split(), start=1
    )
} | {"once": 1, "twice": 2}
_NOT_UNITS = frozenset(
    "a an and are as at be before after but by can each every for from if in is may must not of on "
    "or per shall should than that the then to until when which while will with without".split()
)
_MONTH_NAMES = (
    "january february march april may june july august september october november december".split()
)

# Parts of 1.2.3, 10:30 and 24/7 are not amounts of their own.
_AMOUNT = (
    r"(?P<symbol>[€$£])?"
    r"(?:(?P<digits>(?>\d+(?:,\d{3})*(?:\.\d+)?))(?![.:/]\d)"
    rf"|(?P<word>{'|'.join(NUMBER_WORDS)})\b(?!-time))"
    r"(?:[ \t-]?(?P<percent>%)|[ \t-]+(?P<unit>[^\W\d_]+)|(?P<joined>[^\W\d_]+))?"
    r"(?:[ \t]+(?P<next>[^\W\d_]+))?"
)
_QUANTITY = re.compile(r"(?<![\w.,-])(?<!\d[:/])" + _AMOUNT, re.IGNORECASE)
_RANGE_END = re.compile(r"[ \t]*(?P<joiner>[-\u2013]|to\b|and\b)[ \t]*" + _AMOUNT, re.IGNORECASE)
_BETWEEN = re.compile(r"\bbetween[ \t]+$", re.IGNORECASE)
_DATE = re.compile(
    r"(?<![\w-])(?:(?P<iso>\d{4}-\d\d-\d\d)"
    rf"|(?P<day>\d\d?)[ \t]+(?P<month>{'|'.join(_MONTH_NAMES)}),?[ \t]+(?P<year>\d{{4}})"
    rf"|(?P<month2>{'|'.join(_MONTH_NAMES)})[ \t]+(?P<day2>\d\d?),?[ \t]+(?P<year2>\d{{4}})"
    r")(?![\w-])",
    re.IGNORECASE,
)


def find_quantities(text: str) -> tuple[Quantity, ...]:
    dates = [item for match in _DATE.finditer(text) if (item := _date(match))]
    found = list(dates)
    position = passed = 0
    while match := _QUANTITY.search(text, position):
        while passed < len(dates) and dates[passed].end <= match.start():
            passed += 1
        if passed < len(dates) and dates[passed].start <= match.start():
            position = dates[passed].end
            continue
        # Continue right after the number, because the next word may start another quantity.
        position = match.end("digits") if match["digits"] else match.end("word")
        kind, value, end = _read(match)
        high = None
        if kind and (other := _RANGE_END.match(text, position)):
            is_range = other["joiner"].lower() != "and" or _BETWEEN.search(
                text[max(0, match.start() - 20) : match.start()]
            )
            other_kind, factor, other_end = _read(other, factor_only=True)
            low, top = _number(match) * factor, _number(other) * factor
            same_kind = not match["symbol"] or _SYMBOLS[match["symbol"]] == other_kind
            if is_range and low < top and (same_kind or other_kind == "count"):
                kind = _SYMBOLS[match["symbol"]] if match["symbol"] else other_kind
                value, high, end = low, top, other_end
                position = other.end("digits") if other["digits"] else other.end("word")
        if kind and value != float("inf") and high != float("inf"):
            found.append(Quantity(kind, value, high, match.start(), end))
    return tuple(sorted(found, key=lambda item: item.start))


def _number(match: re.Match[str]) -> float:
    if match["word"]:
        return float(NUMBER_WORDS[match["word"].lower()])
    return float(match["digits"].replace(",", ""))


def _read(match: re.Match[str], *, factor_only: bool = False) -> tuple[str, float, int]:
    """Return the kind, the value (or only its unit's factor) and where the amount ends."""
    word = (match["word"] or "").lower()
    unit = singular((match["unit"] or match["joined"] or "").lower())
    number = 1.0 if factor_only else _number(match)
    number_end = match.end("digits") if match["digits"] else match.end("word")
    if match["joined"] and unit == "s":
        unit = ""  # "The 1990s" is not a number of seconds.
    unit_end = match.end("unit") if match["unit"] else match.end("joined")
    if word == "one" and unit not in TIME_UNITS:
        return "", number, number_end  # Usually not a number: "one of", "the one that".
    if symbol := match["symbol"] or match["percent"]:
        return _SYMBOLS[symbol], number, max(number_end, match.end("percent"))
    if unit in ("business", "working") and singular((match["next"] or "").lower()) == "day":
        return "business day", number, match.end("next")
    if unit in _SECONDS:
        return "duration", number * _SECONDS[unit], unit_end
    if unit in _MONTHS:
        return "month", number * _MONTHS[unit], unit_end
    if not unit or unit in _NOT_UNITS or word in ("once", "twice"):
        return "count", number, number_end
    return unit, number, unit_end


def _date(match: re.Match[str]) -> Quantity | None:
    try:
        if match["iso"]:
            found = date.fromisoformat(match["iso"])
        else:
            month = _MONTH_NAMES.index((match["month"] or match["month2"]).lower()) + 1
            found = date(
                int(match["year"] or match["year2"]), month, int(match["day"] or match["day2"])
            )
    except ValueError:
        return None  # Such as 31 February.
    return Quantity("date", found.toordinal(), None, match.start(), match.end())


def singular(unit: str) -> str:
    return unit[:-1] if len(unit) > 2 and unit.endswith("s") and not unit.endswith("ss") else unit
