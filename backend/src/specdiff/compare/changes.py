"""Find what changed between two versions of one requirement, using only rules.

The rules prefer silence to a wrong claim. `material` needs a rule that proves a change, and
`non_material` needs rules that account for every difference. Everything else is `uncertain`, for a
model or a person to decide.
"""

import itertools
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from specdiff.compare.quantities import TIME_UNITS, Quantity, find_quantities, singular
from specdiff.compare.wording import content_words
from specdiff.ingest.requirements import Requirement

# Store with every saved result. Change it whenever the same input could give another result.
CHANGE_RULES_VERSION = "changes-v1"

# Longer requirements are left `uncertain`, so that a hostile document cannot take long.
MAX_TEXT = 20_000
MAX_SOURCE = 60_000
MAX_SENTENCES = 40
MAX_AMOUNTS = 100

Verdict = Literal["material", "non_material", "uncertain"]
ChangeKind = Literal["amount", "strength", "negation", "condition", "exception", "obligation"]
Direction = Literal["higher", "lower", "stronger", "weaker"]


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


@dataclass(frozen=True, slots=True)
class Difference:
    """A difference that a rule found. `old` is None if something was added, `new` if removed.

    `material` is False if both sides mean the same, such as 1 hour and 60 minutes.
    """

    kind: ChangeKind
    old: Quote | None
    new: Quote | None
    material: bool
    direction: Direction | None = None


@dataclass(frozen=True, slots=True)
class Assessment:
    verdict: Verdict
    differences: tuple[Difference, ...] = ()
    explained: bool = False  # Whether the differences account for everything that changed.


def assess_change(old: Requirement, new: Requirement) -> Assessment:
    if old.text == new.text:
        return Assessment("non_material", explained=True)
    if max(len(old.text), len(new.text)) > MAX_TEXT:
        return Assessment("uncertain")
    if max(len(old.source_text), len(new.source_text)) > MAX_SOURCE:
        return Assessment("uncertain")
    before, after = _read(old.text), _read(new.text)
    for side in (before, after):
        amounts = sum(len(sentence.amounts()) for sentence in side)
        if len(side) > MAX_SENTENCES or amounts > MAX_AMOUNTS:
            return Assessment("uncertain")
    return _Comparison(old, new, before, after).run()


# Reading


@dataclass(frozen=True, slots=True)
class _Token:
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
class _Amount(_Token):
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
class _Sentence:
    tokens: list[_Token]
    start: int
    end: int
    words: frozenset[str]
    skipped: set[int] = field(default_factory=set)  # Starts of tokens that a rule explained.

    def rest(self) -> list[_Token]:
        return [token for token in self.tokens if token.start not in self.skipped]

    def modals(self) -> list[_Token]:
        return [token for token in self.rest() if token.modal]

    def amounts(self) -> list[_Amount]:
        return [token for token in self.rest() if isinstance(token, _Amount)]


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

_EXCEPTIONS = frozenset({"unless", "except", "excluding"})
_CONDITIONS = frozenset(
    "if when whenever while until once where provided during after before".split()
)
_JOINERS = frozenset(
    "and or but that which who whose if when whenever while until unless once where except only "
    "because so then without".split()
)
# Without digits these can still say how much or how often, so they may replace an amount.
_AMOUNT_WORDS = (
    TIME_UNITS
    | _JOINERS & {"once"}
    | frozenset(
        "hourly daily nightly weekly monthly quarterly yearly annual annually every each per both "
        "half quarter dozen pair single double triple zero hundred thousand million first second "
        "third one fifteen twenty thirty forty fifty sixty seventy eighty ninety always "
        "immediately continuous continuously".split()
    )
)


def _read(text: str) -> list[_Sentence]:
    amounts, dropped = _amounts(text)
    sentences: list[_Sentence] = []
    tokens: list[_Token] = []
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


def _next_place(match: re.Match[str], amounts: Mapping[int, _Token]) -> int:
    """Go to the end of the match, unless an amount begins inside it."""
    for place in range(match.start() + 1, match.end()):
        if place in amounts:
            return place
    return match.end()


def _token(match: re.Match[str], dropped: set[int]) -> _Token | None:
    start, end = match.span()
    if match["gap"]:
        return None
    if match["negator"]:
        return None if start in dropped else _Token(("not",), start, end)
    if match["required"] or match["recommended"] or match["modal"]:
        word = (match["modal"] or "").lower()
        if match["modal"] == "May" and start > 0:
            return _Token(("may (month)",), start, end)
        negated = bool(match["modal_not"])
        if negated and match.end("modal") in dropped:
            negated, end = False, match.end("modal")
        strength = _STRENGTHS.get(word, 3 if match["required"] else 2)
        # "may not" forbids or only allows not to, and "not required to" forbids nothing.
        if match["required_not"] or match["recommended_not"] or (word == "may" and negated):
            key: tuple[object, ...] = ("modal", " ".join(match[0].lower().split()))
            return _Token(key, start, end, modal=True, negated=True)
        key = ("modal", strength, negated)
        return _Token(key, start, end, modal=True, strength=strength, negated=negated)
    word = match[0].replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    # "The System" is "the system", but "US" is not "us".
    word = word.lower() if word[1:].islower() or len(word) == 1 else word
    return None if word in _SILENT else _Token((word,), start, end)


def _amounts(text: str) -> tuple[dict[int, _Amount], set[int]]:
    """Return amounts by where they begin, and places of a "not" that belongs to an amount."""
    found: dict[int, _Amount] = {}
    dropped: set[int] = set()
    reached = 0
    for item in find_quantities(text):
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
                if between.isdisjoint(_JOINERS):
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
        found[start] = _Amount(
            key, start, end, item=item, bound=bound, shown=start if shown is None else shown
        )
    return found, dropped


def _space_before(text: str, place: int) -> int:
    while place > 0 and text[place - 1] == " ":
        place -= 1
    return place


def _sentence(text: str, tokens: list[_Token]) -> _Sentence:
    start, end = tokens[0].start, tokens[-1].end
    return _Sentence(_main_part_first(tokens), start, end, content_words(text[start:end]))


def _main_part_first(tokens: list[_Token]) -> list[_Token]:
    """Turn "If X, the system shall Y" into "the system shall Y if X".

    Only if the rest is one simple statement. Otherwise the condition could belong to a part of it.
    """
    lead = tokens[0].key[0]
    timed = isinstance(tokens[0], _Amount) and tokens[0].bound is not None
    if not timed and lead not in _EXCEPTIONS | _CONDITIONS:
        return tokens
    comma = next((n for n, token in enumerate(tokens) if token.key == (",",)), None)
    if comma is None:
        return tokens
    first, rest = tokens[:comma], tokens[comma + 1 :]
    keys = {token.key[0] for token in rest}
    simple = keys.isdisjoint(_JOINERS | _CONDITIONS | _EXCEPTIONS | {",", "not"})
    modals = [token for token in rest if token.modal]
    if (
        not simple
        or len(modals) > 1
        or any(x.negated for x in modals)
        or any(x.modal for x in first)
    ):
        return tokens
    return rest + first


# Comparing


class _Comparison:
    def __init__(
        self,
        old: Requirement,
        new: Requirement,
        before: list[_Sentence],
        after: list[_Sentence],
    ) -> None:
        self.old, self.new = old, new
        self.before, self.after = before, after
        self.differences: list[Difference] = []
        self.explained = True

    def run(self) -> Assessment:
        same = [_keys(x) for x in self.before] == [_keys(x) for x in self.after]
        pairs = _pair(self.before, self.after)
        for first, second in pairs:
            self._clause(first, second)
        self._amounts(pairs)
        for first, second in pairs:
            self._strength(first, second)
            self._negation(first, second)
        self._whole_sentences(pairs)
        if any(item.material for item in self.differences):
            verdict: Verdict = "material"
        else:
            verdict = "non_material" if same else "uncertain"
        explained = same or (verdict == "material" and self.explained)
        for first, second in pairs:
            explained = explained and _masks(first.rest()) == _masks(second.rest())
        return Assessment(verdict, tuple(self.differences), explained)

    def _add(
        self,
        kind: ChangeKind,
        old: tuple[int, int] | None,
        new: tuple[int, int] | None,
        *,
        material: bool = True,
        direction: Direction | None = None,
    ) -> None:
        before = _quote(self.old, *old) if old else None
        after = _quote(self.new, *new) if new else None
        self.differences.append(Difference(kind, before, after, material, direction))

    def _clause(self, first: _Sentence, second: _Sentence) -> None:
        """Find one added or removed condition or exception in an otherwise equal sentence."""
        added = len(second.tokens) > len(first.tokens)
        short, long = (first, second) if added else (second, first)
        clause = _inserted(short.tokens, long.tokens)
        if not clause:
            return
        word = clause[1 if clause[0].key == ("only",) else 0].key[0]
        kind: ChangeKind = "exception" if word in _EXCEPTIONS else "condition"
        span = (min(token.start for token in clause), max(token.end for token in clause))
        long.skipped |= {token.start for token in clause}
        self._add(kind, None if added else span, span if added else None)

    def _amounts(self, pairs: Sequence[tuple[_Sentence, _Sentence]]) -> None:
        left: list[tuple[list[_Amount], list[_Amount]]] = []
        for first, second in pairs:
            old, new = first.amounts(), second.amounts()
            if _masks(first.rest()) == _masks(second.rest()):
                matched = list(zip(old, new, strict=True))
                old, new = [], []
            else:
                matched, old, new = _take_equal(old, new)
            unclear = _changed_rates(matched, first, second)
            for x, y in matched:
                if x.start in unclear or not self._comparable(x, y, first, second):
                    self.explained = False
                else:
                    self._amount(x, y, first, second)
            left.append((old, new))
        paired_old = {id(first) for first, _ in pairs}
        paired_new = {id(second) for _, second in pairs}
        spare_old = [x for s in self.before if id(s) not in paired_old for x in s.amounts()]
        spare_new = [y for s in self.after if id(s) not in paired_new for y in s.amounts()]

        # An amount that only moved to another sentence did not change.
        rest_old = [x for old, _ in left for x in old] + spare_old
        rest_new = [y for _, new in left for y in new] + spare_new
        _, rest_old, rest_new = _take_equal(rest_old, rest_new)
        for (first, second), (old, new) in zip(pairs, left, strict=True):
            old = [x for x in old if x in rest_old]
            new = [y for y in new if y in rest_new]
            for x in list(old):
                fits = [y for y in new if self._comparable(x, y, first, second)]
                rivals = [z for z in old if fits and self._comparable(z, fits[0], first, second)]
                if len(fits) == 1 and len(rivals) == 1:
                    if _changed_rates([(x, fits[0])], first, second):
                        self.explained = False
                    else:
                        self._amount(x, fits[0], first, second)
                    old.remove(x)
                    new.remove(fits[0])
                    rest_old.remove(x)
                    rest_new.remove(fits[0])
            if old and new:
                self.explained = False
        # An amount appeared or disappeared, and nothing in the other version could stand for it.
        shown_old = {x.start for x in rest_old if x not in spare_old}
        shown_new = {y.start for y in rest_new if y not in spare_new}
        if rest_old and not rest_new and not _may_hold_amount(self.after):
            for x in rest_old:
                if x.start in shown_old and self._is_new_amount(x, self.old, self.after):
                    self._add("amount", (x.shown, x.end), None)
        elif rest_new and not rest_old and not _may_hold_amount(self.before):
            for y in rest_new:
                if y.start in shown_new and self._is_new_amount(y, self.new, self.before):
                    self._add("amount", None, (y.shown, y.end))
        elif rest_old or rest_new:
            self.explained = False

    def _is_new_amount(self, token: _Amount, item: Requirement, other: list[_Sentence]) -> bool:
        """Whether the other version neither repeats this amount nor could mean it with words."""
        written = item.text[token.item.start : token.item.end]
        if not any(character.isdigit() for character in written) and token.item.kind not in (
            "duration",
            "month",
            "business day",
        ):
            return False  # "The two servers" and "the servers" can be the same thing.
        return all(
            (x.item.kind, x.value) != (token.item.kind, token.value)
            for sentence in other
            for x in sentence.tokens
            if isinstance(x, _Amount)
        )

    def _comparable(self, x: _Amount, y: _Amount, first: _Sentence, second: _Sentence) -> bool:
        """Whether two amounts measure the same thing, as far as their units show."""
        if (x.item.high is None) != (y.item.high is None):
            return False  # "8 to 64" can be "at least 8 and at most 64".
        if x.item.kind == y.item.kind:
            return True
        if {x.item.kind, y.item.kind} & _KNOWN_UNITS:
            return False
        # "5 failed attempts" and "3 attempts": the noun is not always right after the number.
        return bool(_following(x, first) & _following(y, second))

    def _amount(self, x: _Amount, y: _Amount, first: _Sentence, second: _Sentence) -> None:
        old, new = (x.shown, x.end), (y.shown, y.end)
        before, after = x.value, y.value
        if before == after:
            if x.bound == y.bound:
                if self.old.text[slice(*old)].lower() != self.new.text[slice(*new)].lower():
                    self._add("amount", old, new, material=False)
            elif x.bound and y.bound and _negations(first) == _negations(second):
                self._add("amount", old, new)
            else:
                self.explained = False
            return
        if x.bound != y.bound and abs(before[0] - after[0]) <= 1:
            self.explained = False  # "More than 4 attempts" is "at least 5 attempts".
            return
        direction: Direction | None = None
        if x.item.kind != "date" and before[1] is None and after[1] is None:
            direction = "higher" if after[0] > before[0] else "lower"
        self._add("amount", old, new, direction=direction)

    def _strength(self, first: _Sentence, second: _Sentence) -> None:
        old, new = first.modals(), second.modals()
        if len(old) != len(new):
            self.explained = False
            return
        if len(old) > 1 and _masks(first.rest()) != _masks(second.rest()):
            if [x.key for x in old] != [y.key for y in new]:
                self.explained = False
            return
        for x, y in zip(old, new, strict=True):
            if x.negated != y.negated:
                continue  # `_negation` decides about these.
            if x.strength is None or y.strength is None:
                self.explained = self.explained and x.key == y.key
                continue
            spans = ((x.start, x.end), (y.start, y.end))
            if x.strength != y.strength:
                direction: Direction = "stronger" if y.strength > x.strength else "weaker"
                self._add("strength", *spans, direction=direction)
            elif self.old.text[x.start : x.end].lower() != self.new.text[y.start : y.end].lower():
                self._add("strength", *spans, material=False)

    def _negation(self, first: _Sentence, second: _Sentence) -> None:
        """Find a "not" that was added or removed while all other words stayed."""
        old, new = first.rest(), second.rest()
        if _core(old) != _core(new):
            return
        before, after = [x for x in old if _is_not(x)], [y for y in new if _is_not(y)]
        if abs(len(before) - len(after)) != 1:
            return
        self._add("negation", _negated_place(before, old), _negated_place(after, new))
        first.skipped |= {token.start for token in old if _is_not(token) or token.modal}
        second.skipped |= {token.start for token in new if _is_not(token) or token.modal}

    def _whole_sentences(self, pairs: Sequence[tuple[_Sentence, _Sentence]]) -> None:
        """Find obligations that only one version has."""
        paired = {id(sentence) for pair in pairs for sentence in pair}
        gone = [sentence for sentence in self.before if id(sentence) not in paired]
        fresh = [sentence for sentence in self.after if id(sentence) not in paired]
        if gone and fresh:
            self.explained = False  # One could be the other in new words.
            return
        known = frozenset[str]().union(*(x.words for x in (self.after if gone else self.before)))
        for sentence in gone or fresh:
            repeated = len(sentence.words & known) * 2 >= len(sentence.words)
            if repeated or not sentence.modals():
                self.explained = False
                continue
            span = (sentence.start, sentence.end)
            self._add("obligation", span if gone else None, None if gone else span)


_KNOWN_UNITS = frozenset(
    {"duration", "month", "business day", "percent", "euro", "dollar", "pound", "date", "count"}
)


def _keys(sentence: _Sentence) -> list[tuple[object, ...]]:
    return [token.key for token in sentence.tokens]


def _masks(tokens: Iterable[_Token]) -> list[tuple[object, ...]]:
    return [token.mask for token in tokens]


def _core(tokens: Iterable[_Token]) -> list[tuple[object, ...]]:
    """All words but "not". With limits, because "not more than 9" is "at most 9"."""
    return [
        ("amount", x.bound) if isinstance(x, _Amount) else x.key
        for x in tokens
        if not x.modal and not _is_not(x) and x.key != (",",)
    ]


def _negations(sentence: _Sentence) -> int:
    return sum(_is_not(token) for token in sentence.tokens)


def _is_not(token: _Token) -> bool:
    return token.negated or token.key == ("not",)


def _negated_place(negators: list[_Token], tokens: list[_Token]) -> tuple[int, int] | None:
    """The words to show for one side: its last "not", or else the obligation word."""
    shown = negators[-1:] or [token for token in tokens if token.modal]
    return (shown[0].start, shown[0].end) if shown else None


def _pair(before: list[_Sentence], after: list[_Sentence]) -> list[tuple[_Sentence, _Sentence]]:
    """Pair sentences about the same thing, the most alike first."""
    if len(before) == len(after) == 1:
        return [(before[0], after[0])]
    offers = []
    for x, first in enumerate(before):
        for y, second in enumerate(after):
            total = len(first.words) + len(second.words)
            alike = 2 * len(first.words & second.words) / total if total else 0.0
            if _keys(first) == _keys(second):
                alike = 2.0
            if alike >= 0.5:
                offers.append((-alike, abs(x - y), x, y))
    used_old, used_new, pairs = set[int](), set[int](), []
    for _, _, x, y in sorted(offers):
        if x not in used_old and y not in used_new:
            used_old.add(x)
            used_new.add(y)
            pairs.append((x, y))
    return [(before[x], after[y]) for x, y in sorted(pairs)]


def _inserted(short: list[_Token], long: list[_Token]) -> list[_Token]:
    """The condition or exception that makes the short sentence into the long one, if any."""
    short = [token for token in short if token.key != (",",)]
    long = [token for token in long if token.key != (",",)]
    extra = len(long) - len(short)
    if extra < 2:
        return []
    a, b = _masks(short), _masks(long)
    prefix = 0
    while prefix < len(a) and a[prefix] == b[prefix]:
        prefix += 1
    suffix = 0
    while suffix < len(a) and a[-1 - suffix] == b[-1 - suffix]:
        suffix += 1
    for place in range(len(a) - suffix, prefix + 1):
        words = [token.key[0] for token in long[place : place + 2]]
        if words[0] == "only":
            words.pop(0)
        if words and words[0] in _EXCEPTIONS | _CONDITIONS:
            return long[place : place + extra]
    return []


def _take_equal(
    old: list[_Amount], new: list[_Amount]
) -> tuple[list[tuple[_Amount, _Amount]], list[_Amount], list[_Amount]]:
    """Match equal amounts and return what is left on each side."""
    matched, left_new = [], list(new)
    left_old = []
    for x in old:
        partner = next((y for y in left_new if y.key == x.key), None)
        if partner:
            left_new.remove(partner)
            matched.append((x, partner))
        else:
            left_old.append(x)
    return matched, left_old, left_new


def _following(token: _Amount, sentence: _Sentence) -> set[str]:
    later = [x for x in sentence.tokens if x.start >= token.end][:3]
    words = {singular(str(x.key[0])) for x in later if len(x.key) == 1}
    return words - _JOINERS - _CONDITIONS | {token.item.kind}


def _changed_rates(
    pairs: Sequence[tuple[_Amount, _Amount]], first: _Sentence, second: _Sentence
) -> set[int]:
    """Places of old amounts that count something per time, where the time changed as well.

    "300 requests per minute" and "5 requests per second" are equal, so neither part proves
    anything.
    """
    unclear = set()
    for x, y in pairs:
        old, new = _per(x, first), _per(y, second)
        if (old and old.key) != (new and new.key):
            unclear |= {x.start, *([old.start] if old else [])}
    return unclear


def _per(token: _Amount, sentence: _Sentence) -> _Token | None:
    """The period in "5 requests per minute", "twice a year" or "3 checks every 2 hours"."""
    later = [x for x in sentence.tokens if x.start >= token.end][:4]
    for before, period in itertools.pairwise([token, *later]):
        if before.key[0] in ("per", "every", "each") or period.key[0] in TIME_UNITS:
            return period
    return None


def _may_hold_amount(sentences: list[_Sentence]) -> bool:
    return any(
        len(token.key) == 1
        and (
            singular(str(token.key[0])) in _AMOUNT_WORDS
            or any(character.isdigit() for character in str(token.key[0]))
        )
        for sentence in sentences
        for token in sentence.tokens
    )


# Quoting

_BREAK = re.compile(r"\r\n|\r|\n")
_MARKUP = r"[\s*_`~>|\\]*"


def find_quote(item: Requirement, words: str) -> Quote | None:
    """Find words that someone claims a requirement contains. None if it does not."""
    words = " ".join(words.split())
    if not re.search(r"\w", words):
        return None
    match = re.search(rf"(?<!\w){re.escape(words)}(?!\w)", item.text)
    return _quote(item, *match.span()) if match else None


def _quote(item: Requirement, start: int, end: int) -> Quote:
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
