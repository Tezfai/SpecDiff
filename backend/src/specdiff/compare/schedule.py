"""Find times of day and how often something happens: "15:00", "4 pm", "monthly", "twice a year".

They are kept apart from `quantities.py`, because matching and search also use that one. Here a
wrong reading could only change what is said about a change.
"""

import re

from specdiff.compare.quantities import NUMBER_WORDS, Quantity

TIME_OF_DAY = "time of day"  # In minutes after midnight.
# How often, in seconds from one time to the next. The kinds stay apart, because "twice a year" and
# "every 6 months" are close and still not the same. Two amounts of one kind can be compared.
PERIOD = "calendar period"  # "monthly", "every month", "once a month"
DAYS = "interval in days"  # "every 30 days", "every 2 hours"
MONTHS = "interval in months"  # "every 6 months"
TIMES = "times in a period"  # "twice a year"
FREQUENCIES = frozenset({PERIOD, DAYS, MONTHS, TIMES})

_MONTH = 2_629_800  # A twelfth of 365.25 days.
_SECONDS = {"second": 1, "minute": 60, "hour": 3_600, "day": 86_400, "week": 604_800}
_LONG = {"month": _MONTH, "quarter": 3 * _MONTH, "year": 12 * _MONTH}
_UNITS = _SECONDS | _LONG
_ADVERBS = {
    "hourly": "hour",
    "daily": "day",
    "weekly": "week",
    "monthly": "month",
    "quarterly": "quarter",
    "annual": "year",
    "annually": "year",
    "yearly": "year",
}

_CLOCK = re.compile(
    # A second time may follow a hyphen: 09:00-17:00.
    r"(?:(?<![\w.,:/+-])|(?<=:\d\d-))(?P<hour>\d{1,2})(?::(?P<minute>[0-5]\d))?"
    r"(?:[ ]?(?P<half>[ap])(?:m\b|\.m\b(?:\.(?=[ ]+(?-i:[a-z])))?))?(?![\w:/]|\.\d)",
    re.IGNORECASE,
)
_COUNT = (
    rf"\d+(?:\.\d+)?|{'|'.join(word for word in NUMBER_WORDS if word not in ('once', 'twice'))}"
)
_UNIT = "|".join(_UNITS)
_ADVERB = "|".join(_ADVERBS)
_END = r"(?![\w'\u2019-])"
_FREQUENCY = re.compile(
    r"(?<![\w.,-])(?<!half )(?<!semi )(?<!bi )(?:"
    rf"(?:(?P<single>once)|(?P<double>twice)|(?P<count>{_COUNT})[ ]times)[ ]"
    rf"(?:(?P<often>{_ADVERB})"
    rf"|(?:an?|per|every|each)[ ](?:(?P<many>{_COUNT})[ ])?(?P<period>{_UNIT})s?)"
    rf"|(?:every|each)[ ](?:(?P<interval>{_COUNT})[ ])?(?P<unit>{_UNIT})s?"
    rf"|(?P<adverb>{_ADVERB})"
    rf"){_END}",
    re.IGNORECASE,
)


def find_schedule(text: str) -> tuple[Quantity, ...]:
    found = [item for match in _CLOCK.finditer(text) if (item := _time(match))]
    found += [item for match in _FREQUENCY.finditer(text) if (item := _frequency(match))]
    return tuple(sorted(found, key=lambda item: item.start))


def may_be_the_same_time(old: str, new: str) -> bool:
    """Whether two different times can mean one: "3:00" can be 15:00, and 24:00 is 00:00."""
    x, y = _CLOCK.fullmatch(old), _CLOCK.fullmatch(new)
    first, second = x and _time(x), y and _time(y)
    if not (x and y and first and second):
        return True
    apart = abs(first.value - second.value)
    return apart == 1_440 or (apart == 720 and not (_is_exact(x) and _is_exact(y)))


def _is_exact(match: re.Match[str]) -> bool:
    return bool(match["half"]) or match["hour"][0] == "0" or int(match["hour"]) > 12


def _time(match: re.Match[str]) -> Quantity | None:
    hour, minute, half = int(match["hour"]), int(match["minute"] or 0), match["half"]
    if half:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if half.lower() == "p" else 0)
    elif match["minute"] is None or len(match["hour"]) == 1:
        return None  # 7 can be anything, and 1:15 is often a ratio.
    if hour * 60 + minute > 1_440:
        return None
    return Quantity(TIME_OF_DAY, hour * 60 + minute, None, *match.span())


def _frequency(match: re.Match[str]) -> Quantity | None:
    unit = (match["period"] or match["unit"] or "").lower()
    if name := match["adverb"] or match["often"]:
        unit = _ADVERBS[name.lower()]
    many = _number(match["many"] or match["interval"])
    count = 2.0 if match["double"] else _number(match["count"]) or 1.0
    if many == 0 or (unit == "second" and many is None):
        return None  # "Every second week" is not about seconds.
    seconds = _UNITS[unit] * (many or 1) / count
    if count != 1:
        kind = TIMES
    elif many is None:
        kind = PERIOD
    else:
        kind = MONTHS if unit in _LONG else DAYS
    return Quantity(kind, seconds, None, *match.span())


def _number(text: str | None) -> float | None:
    if text is None:
        return None
    return float(NUMBER_WORDS.get(text.lower()) or text)
