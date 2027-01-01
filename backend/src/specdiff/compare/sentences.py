"""Read the sentences of a requirement as words, amounts and obligations that can be compared."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from specdiff.compare.quantities import TIME_UNITS, Quantity, find_quantities
from specdiff.compare.schedule import find_schedule
from specdiff.compare.wording import content_words


@dataclass(frozen=True, slots=True)
class Token:
    """`key` is what is compared: words that mean the same have equal keys."""

    key: tuple[object, ...]
    start: int
    end: int
    modal: bool = False
    strength: int | None = None  # Of a modal: 1 optional, 2 recommended, 3 mandatory.
    negated: bool = False

    @property
    def mask(self) -> tuple[object, ...]:
        """What is left when amounts and the strength of obligations are compared separately."""
        return ("modal", self.negated) if self.modal else self.key


@dataclass(frozen=True, slots=True, kw_only=True)
class Amount(Token):
    item: Quantity
    bound: str | None  # "<=", "<", ">=" or ">" if the words around it say so.
    shown: int  # Where its quote starts. Earlier than `start` in "not take longer than 5 days".

    @property
    def mask(self) -> tuple[object, ...]:
        return ("amount",)

    @property
    def value(self) -> tuple[float, float | None]:
        """Rounded, because 0.1 + 0.2 is not exactly 0.3."""
        high = self.item.high
        return round(self.item.value, 6), None if high is None else round(high, 6)


@dataclass(slots=True)
class Sentence:
    tokens: list[Token]
    start: int
    end: int
    words: frozenset[str]
    skipped: set[int] = field(default_factory=set)  # Starts of tokens that a rule explained.

    def rest(self) -> list[Token]:
        return [token for token in self.tokens if token.start not in self.skipped]

    def modals(self) -> list[Token]:
        return [token for token in self.rest() if token.modal]

    def amounts(self) -> list[Amount]:
        return [token for token in self.rest() if isinstance(token, Amount)]


_NOT = r"(?:[ ]+not\b|n['\u2019]t\b|[ ]+never\b)"
_LEXER = re.compile(
    r"(?P<required>\b(?:is|are|be)(?P<required_not>[ ]+not)?[ ]+required[ ]+to\b)"
    r"|(?P<recommended>\b(?:is|are)(?P<recommended_not>[ ]+not)?[ ]+recommended[ ]+to\b)"
    rf"|\b(?P<modal>must|shall|should|may(?![ ]+\d))(?:(?P<modal_not>{_NOT})|\b)"
    r"|(?P<negator>\b(?:not|never|cannot|can[ ]not|can['\u2019]t|no)\b)"
    r"|(?P<stop>[.!?;]+(?=\s|$))"
    r"|(?P<word>\w+(?:[.:/@'\u2019]\w+)*)"
    r"|(?P<gap>\s+|(?<=\w)[-\u2010\u2011](?=\w))"
    r"|(?P<other>.)",
    re.IGNORECASE | re.DOTALL,
)
_STRENGTHS = {"must": 3, "shall": 3, "should": 2, "may": 1}
# Dropping these cannot change what is required.
_SILENT = frozenset({"a", "an", "the", "be"})
# Only words that mean the same in every sentence. "Fix" does not: a date is fixed, not repaired.
_SAME = {
    "retain": "keep",
    "retains": "keeps",
    "retained": "kept",
    "retaining": "keeping",
    "begin": "start",
    "begins": "starts",
    "begun": "started",
    "beginning": "starting",
    "commence": "start",
    "commences": "starts",
    "commenced": "started",
    "purchase": "buy",
    "purchases": "buys",
    "purchased": "bought",
    "purchasing": "buying",
    "personnel": "staff",
}

_AT_MOST = (
    "at most|up to|within|(?:no|not) (?:more|later|longer|greater|higher) than"
    "|(?:a |the )?maximum of|less than or equal to"
)
_AT_LEAST = (
    "at least|(?:no|not) (?:less|fewer|shorter|lower) than|(?:a |the )?minimum of"
    "|greater than or equal to"
)
_BOUND = re.compile(
    rf"\b(?:(?P<most>{_AT_MOST})|(?P<least>{_AT_LEAST})"
    r"|(?P<less>(?:less|fewer|shorter|lower) than|under|below)"
    r"|(?P<more>(?:more|greater|longer|later|older|higher) than|above|exceed(?:s|ed|ing)?))"
    r"[ ]+(?:an?[ ]+|the[ ]+)?$",
    re.IGNORECASE,
)
_BOUND_AFTER = re.compile(
    r"[ ]+or[ ]+(?:(?P<least>more|longer|greater|higher|older|later|above)"
    r"|(?P<most>less|fewer|shorter|lower|younger|earlier|below))\b",
    re.IGNORECASE,
)
_RANGE_START = re.compile(r"\b(?:between|from)[ ]+$", re.IGNORECASE)
# "shall not take more than 5 minutes" is a limit of at most 5 minutes.
_NEGATED_BOUND = re.compile(r"\bnot((?:[ ]+[\w'\u2019-]+){0,4})[ ]*$", re.IGNORECASE)
_REFERENCE = re.compile(
    r"\b(?:section|clause|chapter|appendix|annex|table|figure|page|paragraph|step|item"
    r"|requirement|note|footnote|copyright|see)s?[ ]+$",
    re.IGNORECASE,
)

_SMALL_WORDS = frozenset("and for in of on to with".split())  # Often left out of abbreviations.

EXCEPTIONS = frozenset({"unless", "except", "excluding"})
CONDITIONS = frozenset(
    "if when whenever while until once where provided during after before".split()
)
JOINERS = frozenset(
    "and or but that which who whose if when whenever while until unless once where except only "
    "because so then without".split()
)
# Without digits these can still say how much or how often, so they may replace an amount.
AMOUNT_WORDS = (
    TIME_UNITS
    | JOINERS & {"once"}
    | frozenset(
        "hourly daily nightly weekly monthly quarterly yearly annual annually every each per both "
        "half quarter dozen pair single double triple zero hundred thousand million first second "
        "third one fifteen twenty thirty forty fifty sixty seventy eighty ninety always "
        "immediately continuous continuously noon midday midnight morning afternoon evening".split()
    )
)


def read_sentences(text: str) -> list[Sentence]:
    amounts, dropped = _amounts(text)
    sentences: list[Sentence] = []
    tokens: list[Token] = []
    position = 0
    while position <= len(text):
        if amount := amounts.get(position):
            tokens.append(amount)
            position = amount.end
            continue
        match = _LEXER.match(text, position)
        if match is None or match["stop"]:
            if tokens:
                sentences.append(_sentence(text, tokens))
                tokens = []
            if match is None:
                break
        elif token := _token(match, dropped):
            tokens.append(token)
        position = _next_place(match, amounts)
    return sentences


def _next_place(match: re.Match[str], amounts: Mapping[int, Token]) -> int:
    """Go to the end of the match, unless an amount begins inside it."""
    for place in range(match.start() + 1, match.end()):
        if place in amounts:
            return place
    return match.end()


def _token(match: re.Match[str], dropped: set[int]) -> Token | None:
    start, end = match.span()
    if match["gap"]:
        return None
    if match["negator"]:
        return None if start in dropped else Token(("not",), start, end)
    if match["required"] or match["recommended"] or match["modal"]:
        word = (match["modal"] or "").lower()
        if match["modal"] == "May" and start > 0:
            return Token(("may (month)",), start, end)
        negated = bool(match["modal_not"])
        if negated and match.end("modal") in dropped:
            negated, end = False, match.end("modal")
        strength = _STRENGTHS.get(word, 3 if match["required"] else 2)
        # "may not" forbids or only allows not to, and "not required to" forbids nothing.
        if match["required_not"] or match["recommended_not"] or (word == "may" and negated):
            key: tuple[object, ...] = ("modal", " ".join(match[0].lower().split()))
            return Token(key, start, end, modal=True, negated=True)
        key = ("modal", strength, negated)
        return Token(key, start, end, modal=True, strength=strength, negated=negated)
    word = match[0].replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    # "The System" is "the system", but "US" is not "us".
    word = word.lower() if word[1:].islower() or len(word) == 1 else word
    return None if word in _SILENT else Token((_SAME.get(word, word),), start, end)


def _amounts(text: str) -> tuple[dict[int, Amount], set[int]]:
    """Return amounts by where they begin, and places of a "not" that belongs to an amount."""
    found: dict[int, Amount] = {}
    dropped: set[int] = set()
    reached = 0
    for item in _find_amounts(text):
        lead = text[max(reached, item.start - 60) : item.start]
        if item.start < reached or _REFERENCE.search(lead):
            continue
        start, end, bound = item.start, item.end, None
        shown = None
        if item.high is not None:
            if match := _RANGE_START.search(lead):
                start -= len(lead) - match.start()
        elif match := _BOUND.search(lead):
            start -= len(lead) - match.start()
            bound = {"most": "<=", "least": ">=", "less": "<", "more": ">"}[match.lastgroup or ""]
            if bound in "<>" and (negation := _NEGATED_BOUND.search(lead[: match.start()])):
                between = set(negation[1].lower().split())
                if between.isdisjoint(JOINERS):
                    bound = {"<": ">=", ">": "<="}[bound]
                    place = start - (match.start() - negation.start())
                    dropped |= {place, _space_before(text, place)}
                    shown = place
        elif match := _BOUND_AFTER.match(text, end):
            end = match.end()
            bound = ">=" if match["least"] else "<="
        reached = end
        high = None if item.high is None else round(item.high, 6)
        key = ("amount", item.kind, round(item.value, 6), high, bound)
        found[start] = Amount(
            key, start, end, item=item, bound=bound, shown=start if shown is None else shown
        )
    return found, dropped


def _find_amounts(text: str) -> list[Quantity]:
    """All amounts. "Every 5 days" is one, and not also 5 days."""
    schedule, plain = find_schedule(text), []
    n = 0
    for item in find_quantities(text):
        while n < len(schedule) and schedule[n].end <= item.start:
            n += 1
        if n == len(schedule) or item.end <= schedule[n].start:
            plain.append(item)
        elif item.high is not None:  # "8 to 10 am" stays one range.
            plain.append(item)
            schedule = tuple(x for x in schedule if x.end <= item.start or x.start >= item.end)
    return sorted([*plain, *schedule], key=lambda item: item.start)


def _space_before(text: str, place: int) -> int:
    while place > 0 and text[place - 1] == " ":
        place -= 1
    return place


def _sentence(text: str, tokens: list[Token]) -> Sentence:
    start, end = tokens[0].start, tokens[-1].end
    words = content_words(text[start:end])
    return Sentence(_main_part_first(_without_abbreviations(tokens)), start, end, words)


def _without_abbreviations(tokens: list[Token]) -> list[Token]:
    """Drop "(FMT)" after "Facility Management Team". It names something and requires nothing."""
    kept: list[Token] = []
    n = 0
    while n < len(tokens):
        short = str(tokens[n + 1].key[0]) if n + 2 < len(tokens) else ""
        is_enclosed = tokens[n].key == ("(",) and short and tokens[n + 2].key == (")",)
        if is_enclosed and short.isupper() and 2 <= len(short) <= 8 and short.isalpha():
            words = [str(x.key[0]) for x in kept[-2 * len(short) :] if not isinstance(x, Amount)]
            full = [word for word in words if word not in _SMALL_WORDS]
            if any(
                "".join(word[0] for word in names[-len(short) :]).upper() == short
                for names in (words, full)
            ):
                n += 3
                continue
        kept.append(tokens[n])
        n += 1
    return kept


def _main_part_first(tokens: list[Token]) -> list[Token]:
    """Turn "If X, the system shall Y" into "the system shall Y if X".

    Only if the rest is one simple statement. Otherwise the condition could belong to a part of it.
    """
    lead = tokens[0].key[0]
    timed = isinstance(tokens[0], Amount) and tokens[0].bound is not None
    if not timed and lead not in EXCEPTIONS | CONDITIONS:
        return tokens
    comma = next((n for n, token in enumerate(tokens) if token.key == (",",)), None)
    if comma is None:
        return tokens
    first, rest = tokens[:comma], tokens[comma + 1 :]
    keys = {token.key[0] for token in rest}
    simple = keys.isdisjoint(JOINERS | CONDITIONS | EXCEPTIONS | {",", "not"})
    modals = [token for token in rest if token.modal]
    if (
        not simple
        or len(modals) > 1
        or any(x.negated for x in modals)
        or any(x.modal for x in first)
    ):
        return tokens
    return rest + first
