"""Find what changed between two versions of one requirement, using only rules.

The rules prefer silence to a wrong claim. `material` needs a rule that proves a change, and
`non_material` needs rules that account for every difference. Everything else is `uncertain`, for a
model or a person to decide.
"""

import itertools
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from specdiff.compare.additions import added_clause, added_detail, added_item, added_only
from specdiff.compare.quantities import TIME_UNITS, singular
from specdiff.compare.quotes import Quote, quote_place
from specdiff.compare.rearranging import is_rearranged
from specdiff.compare.restating import is_other_voice
from specdiff.compare.schedule import FREQUENCIES, TIME_OF_DAY, may_be_the_same_time
from specdiff.compare.sentences import (
    AMOUNT_WORDS,
    CONDITIONS,
    JOINERS,
    Amount,
    Sentence,
    Token,
    read_sentences,
)
from specdiff.compare.terms import exclude_each_other
from specdiff.ingest.requirements import Requirement

# Store with every saved result. Change it whenever the same input could give another result.
CHANGE_RULES_VERSION = "changes-v3"

# Longer requirements are left `uncertain`, so that a hostile document cannot take long.
MAX_TEXT = 20_000
MAX_SOURCE = 60_000
MAX_SENTENCES = 40
MAX_AMOUNTS = 100

Verdict = Literal["material", "non_material", "uncertain"]
ChangeKind = Literal[
    "amount",
    "strength",
    "negation",
    "condition",
    "exception",
    "item",
    "detail",
    "term",
    "obligation",
]
Direction = Literal["higher", "lower", "stronger", "weaker"]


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
    before, after = read_sentences(old.text), read_sentences(new.text)
    for side in (before, after):
        amounts = sum(len(sentence.amounts()) for sentence in side)
        if len(side) > MAX_SENTENCES or amounts > MAX_AMOUNTS:
            return Assessment("uncertain")
    return _Comparison(old, new, before, after).run()


class _Comparison:
    def __init__(
        self,
        old: Requirement,
        new: Requirement,
        before: list[Sentence],
        after: list[Sentence],
    ) -> None:
        self.old, self.new = old, new
        self.before, self.after = before, after
        self.differences: list[Difference] = []
        self.explained = True

    def run(self) -> Assessment:
        same = len(self.before) == len(self.after) and all(
            is_rearranged(x, y) or is_other_voice(x, y)
            for x, y in zip(self.before, self.after, strict=True)
        )
        pairs = _pair(self.before, self.after)
        for first, second in pairs:
            self._addition(first, second)
            self._other_term(first, second)
        self._amounts(pairs)
        for first, second in pairs:
            self._strength(first, second)
            self._negation(first, second)
        self._whole_sentences(pairs)
        if any(item.material for item in self.differences):
            verdict: Verdict = "material"
        else:
            verdict = "non_material" if same else "uncertain"
        explained = same or (
            verdict == "material"
            and self.explained
            and all(_masks(x.rest()) == _masks(y.rest()) for x, y in pairs)
        )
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
        before = quote_place(self.old, *old) if old else None
        after = quote_place(self.new, *new) if new else None
        self.differences.append(Difference(kind, before, after, material, direction))

    def _addition(self, first: Sentence, second: Sentence) -> None:
        """Find one condition, exception, detail or part of a list that only one sentence has."""
        added = len(second.tokens) > len(first.tokens)
        short, long = (first, second) if added else (second, first)
        kind: ChangeKind
        others = self.before if added else self.after
        known = frozenset[str]().union(*(sentence.words for sentence in others))
        if clause := added_clause(short.tokens, long.tokens):
            kind, tokens = clause
        elif only := added_only(short.tokens, long.tokens):
            kind, tokens = "condition", only
        elif detail := added_detail(short.tokens, long.tokens, known):
            kind, tokens = "detail", detail
        else:
            item = added_item(short.tokens, long.tokens, known)
            if item is None:
                return
            kind, tokens = "item", item.added
            long.skipped |= {token.start for token in item.long_separators}
            short.skipped |= {token.start for token in item.short_separators}
        span = (min(token.start for token in tokens), max(token.end for token in tokens))
        long.skipped |= {token.start for token in tokens}
        self._add(kind, None if added else span, span if added else None)

    def _other_term(self, first: Sentence, second: Sentence) -> None:
        """Find one word that was replaced by another that excludes it: "before" by "after"."""
        old, new = first.rest(), second.rest()
        if len(old) != len(new):
            return
        changed = [(x, y) for x, y in zip(old, new, strict=True) if x.mask != y.mask]
        if len(changed) != 1 or not exclude_each_other(*changed[0]):
            return
        [(x, y)] = changed
        self._add("term", (x.start, x.end), (y.start, y.end))
        first.skipped.add(x.start)
        second.skipped.add(y.start)

    def _amounts(self, pairs: Sequence[tuple[Sentence, Sentence]]) -> None:
        left: list[tuple[list[Amount], list[Amount]]] = []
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

    def _is_new_amount(self, token: Amount, item: Requirement, other: list[Sentence]) -> bool:
        """Whether the other version neither repeats this amount nor could mean it with words."""
        if token.item.kind == TIME_OF_DAY:
            return False  # "By 17:00" can be "by the end of the working day".
        written = item.text[token.item.start : token.item.end]
        if token.item.kind in FREQUENCIES:
            # "The weekly report" can be "the report", but "once a week" says how often.
            vague = any(_VAGUELY_OFTEN & {str(x.key[0]) for x in s.tokens} for s in other)
            if vague or " " not in written:
                return False
        elif not any(character.isdigit() for character in written) and token.item.kind not in (
            "duration",
            "month",
            "business day",
        ):
            return False  # "The two servers" and "the servers" can be the same thing.
        return all(
            (x.item.kind, x.value) != (token.item.kind, token.value)
            for sentence in other
            for x in sentence.tokens
            if isinstance(x, Amount)
        )

    def _comparable(self, x: Amount, y: Amount, first: Sentence, second: Sentence) -> bool:
        """Whether two amounts measure the same thing, as far as their units show."""
        if (x.item.high is None) != (y.item.high is None):
            return False  # "8 to 64" can be "at least 8 and at most 64".
        if x.item.kind == y.item.kind == TIME_OF_DAY:
            return _zone(x, first) == _zone(y, second)  # 15:00 CET is 14:00 UTC.
        if x.item.kind == y.item.kind or {x.item.kind, y.item.kind} <= FREQUENCIES:
            return True
        if {x.item.kind, y.item.kind} & _KNOWN_UNITS:
            return False
        # "5 failed attempts" and "3 attempts": the noun is not always right after the number.
        return bool(_following(x, first) & _following(y, second))

    def _amount(self, x: Amount, y: Amount, first: Sentence, second: Sentence) -> None:
        old, new = (x.shown, x.end), (y.shown, y.end)
        before, after = x.value, y.value
        if self._may_be_equal(x, y):
            self.explained = False
            return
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
        has_direction = x.item.kind not in FREQUENCIES | {TIME_OF_DAY, "date"}
        if has_direction and before[1] is None and after[1] is None:
            direction = "higher" if after[0] > before[0] else "lower"
        self._add("amount", old, new, direction=direction)

    def _may_be_equal(self, x: Amount, y: Amount) -> bool:
        """Whether different amounts can mean the same, such as "monthly" and "every 30 days"."""
        if x.item.kind == TIME_OF_DAY and x.value != y.value:
            old = self.old.text[x.item.start : x.item.end]
            return may_be_the_same_time(old, self.new.text[y.item.start : y.item.end])
        low, high = sorted((x.item.value, y.item.value))
        return x.item.kind != y.item.kind and x.item.kind in FREQUENCIES and high < low * 1.15

    def _strength(self, first: Sentence, second: Sentence) -> None:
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

    def _negation(self, first: Sentence, second: Sentence) -> None:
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

    def _whole_sentences(self, pairs: Sequence[tuple[Sentence, Sentence]]) -> None:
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
    | FREQUENCIES
    | {TIME_OF_DAY}
)


_VAGUELY_OFTEN = frozenset(
    "regularly regular periodically periodic routinely routine frequently frequent often "
    "repeatedly recurring".split()
)


def _keys(sentence: Sentence) -> list[tuple[object, ...]]:
    return [token.key for token in sentence.tokens]


def _masks(tokens: Iterable[Token]) -> list[tuple[object, ...]]:
    return [token.mask for token in tokens]


def _core(tokens: Iterable[Token]) -> list[tuple[object, ...]]:
    """All words but "not". With limits, because "not more than 9" is "at most 9"."""
    return [
        ("amount", x.bound) if isinstance(x, Amount) else x.key
        for x in tokens
        if not x.modal and not _is_not(x) and x.key != (",",)
    ]


def _negations(sentence: Sentence) -> int:
    return sum(_is_not(token) for token in sentence.tokens)


def _is_not(token: Token) -> bool:
    return token.negated or token.key == ("not",)


def _negated_place(negators: list[Token], tokens: list[Token]) -> tuple[int, int] | None:
    """The words to show for one side: its last "not", or else the obligation word."""
    shown = negators[-1:] or [token for token in tokens if token.modal]
    return (shown[0].start, shown[0].end) if shown else None


def _pair(before: list[Sentence], after: list[Sentence]) -> list[tuple[Sentence, Sentence]]:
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


def _take_equal(
    old: list[Amount], new: list[Amount]
) -> tuple[list[tuple[Amount, Amount]], list[Amount], list[Amount]]:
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


def _following(token: Amount, sentence: Sentence) -> set[str]:
    later = [x for x in sentence.tokens if x.start >= token.end][:3]
    words = {singular(str(x.key[0])) for x in later if len(x.key) == 1}
    return words - JOINERS - CONDITIONS | {token.item.kind}


def _zone(token: Amount, sentence: Sentence) -> object:
    """The time zone after a time of day: "CET" in "15:00 CET"."""
    after = next((x for x in sentence.tokens if x.start >= token.end), None)
    return after.key[0] if after and str(after.key[0]).isupper() else None


def _changed_rates(
    pairs: Sequence[tuple[Amount, Amount]], first: Sentence, second: Sentence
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


def _per(token: Amount, sentence: Sentence) -> Token | None:
    """The period in "5 requests per minute", "twice a year" or "3 checks every 2 hours"."""
    later = [x for x in sentence.tokens if x.start >= token.end][:4]
    for before, period in itertools.pairwise([token, *later]):
        if isinstance(period, Amount) and period.item.kind in FREQUENCIES:
            return period
        if before.key[0] in ("per", "every", "each") or period.key[0] in TIME_UNITS:
            return period
    return None


def _may_hold_amount(sentences: list[Sentence]) -> bool:
    return any(
        len(token.key) == 1
        and (
            singular(str(token.key[0])) in AMOUNT_WORDS
            or any(character.isdigit() for character in str(token.key[0]))
        )
        for sentence in sentences
        for token in sentence.tokens
    )
