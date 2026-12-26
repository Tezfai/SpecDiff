"""Decide which requirements of two versions are the same one, without a model.

A label is weak evidence here, because documents renumber requirements and reuse numbers. Matches
rest on shared words. Position, quantities and labels only support them. Everything except equal
text is an inference, so each result carries its evidence, and close calls are `uncertain`.
"""

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from scipy.sparse import csr_array
from scipy.sparse.csgraph import min_weight_full_bipartite_matching

from specdiff.compare.quantities import find_quantities
from specdiff.compare.wording import content_words, pair_equal_text
from specdiff.ingest.requirements import Requirement

# Store with every saved result. Change it whenever the same input could give another result.
ALIGNER_VERSION = "alignment-v2"

Relation = Literal["same", "split", "merge", "added", "removed", "uncertain"]

MAX_CANDIDATES = 20  # Per requirement.
MAX_COMMON_WORD = 200  # Words in more requirements than this do not suggest a split or merge.
_BLOCK = 256  # Requirements compared at once, to limit memory.


@dataclass(frozen=True, slots=True)
class Weights:
    """How much each signal counts. No embeddings: words carry what they could add.

    The limits were chosen on evals/alignment/dev. Measure again after any change.
    """

    words: float = 0.55
    context: float = 0.20
    values: float = 0.15
    label: float = 0.10
    least_words: float = 0.25  # Below this, nothing else can make a match.
    accept: float = 0.42
    reject: float = 0.30
    margin: float = 0.05
    part: float = 0.60  # How much of a part must come from the whole, for splits and merges.
    gain: float = 0.10  # How much more of the whole each extra part must explain.


@dataclass(frozen=True, slots=True)
class Signals:
    """Evidence for one pair, each from 0 to 1. None means that there was nothing to compare."""

    words: float
    context: float | None
    values: float | None
    label: float | None

    def as_dict(self) -> dict[str, float | None]:
        return {
            "words": self.words,
            "context": self.context,
            "values": self.values,
            "label": self.label,
        }


@dataclass(frozen=True, slots=True)
class Link:
    old: int
    new: int
    score: float  # For ordering and thresholds. It is not a probability.
    signals: Signals


@dataclass(frozen=True, slots=True)
class Alignment:
    """Positions in the old and new lists that belong together, and why."""

    relation: Relation
    old: tuple[int, ...]
    new: tuple[int, ...]
    links: tuple[Link, ...] = ()


@dataclass(frozen=True, slots=True)
class AlignmentResult:
    """Every requirement appears in exactly one group. Groups follow the order of the new list."""

    groups: tuple[Alignment, ...]
    complete: bool  # False if a limit was reached, so some matches may be missing.


def align_requirements(
    old: Sequence[Requirement], new: Sequence[Requirement], weights: Weights | None = None
) -> AlignmentResult:
    return _Aligner(old, new, weights or Weights()).run()


class _Aligner:
    def __init__(
        self, old: Sequence[Requirement], new: Sequence[Requirement], weights: Weights
    ) -> None:
        self.old, self.new, self.weights = old, new, weights
        self.old_terms = [content_words(item.text) for item in old]
        self.new_terms = [content_words(item.text) for item in new]
        self.rarity = _rarity([*self.old_terms, *self.new_terms])
        self.old_weights = [self._weight(terms) for terms in self.old_terms]
        self.new_weights = [self._weight(terms) for terms in self.new_terms]
        self.old_headings = [content_words(" ".join(item.heading_path[-1:])) for item in old]
        self.new_headings = [content_words(" ".join(item.heading_path[-1:])) for item in new]
        self.old_values = [_values(item.text) for item in old]
        self.new_values = [_values(item.text) for item in new]
        self.links: dict[tuple[int, int], Link] = {}
        # For old requirements with too many candidates: the shared words of the best one left out.
        self.left_out: dict[int, float] = {}

    def run(self) -> AlignmentResult:
        equal = pair_equal_text(self.old, self.new)
        free_old = [x for x in range(len(self.old)) if x not in equal]
        taken = set(equal.values())
        free_new = [y for y in range(len(self.new)) if y not in taken]

        candidates = self._candidates(free_old, free_new)
        assigned = _assign(candidates, self.weights.reject)
        groups = self._splits_and_merges(assigned, free_old, free_new)
        done_old = {x for group in groups for x in group.old}
        done_new = {y for group in groups for y in group.new}

        for x, y in equal.items():
            groups.append(Alignment("same", (x,), (y,), (self._link(x, y),)))
        open_pairs = [
            (x, y, score)
            for x, scores in candidates.items()
            for y, score in scores.items()
            if x not in done_old and y not in done_new
        ]
        chosen = {x: y for x, y in assigned.items() if x not in done_old and y not in done_new}
        groups += self._judge(chosen, open_pairs)
        matched_old = {x for group in groups for x in group.old}
        matched_new = {y for group in groups for y in group.new}
        groups += [Alignment("removed", (x,), ()) for x in free_old if x not in matched_old]
        groups += [Alignment("added", (), (y,)) for y in free_new if y not in matched_new]
        complete = not any(self._may_have_missed(group) for group in groups)
        return AlignmentResult(in_reading_order(groups), complete)

    def _may_have_missed(self, group: Alignment) -> bool:
        """Whether a candidate that was left out could have changed this result."""
        if group.relation == "removed":
            return any(x in self.left_out for x in group.old)
        # Rounded like the shared words of the candidates.
        return any(self.left_out.get(x.old, -1) >= round(x.signals.words, 9) for x in group.links)

    # Candidates

    def _candidates(self, free_old: list[int], free_new: list[int]) -> dict[int, dict[int, float]]:
        """Return the best few plausible partners of every old requirement, with their scores."""
        result: dict[int, dict[int, float]] = {x: {} for x in free_old}
        if not free_old or not free_new:
            return result
        columns = {term: n for n, term in enumerate(sorted(self.rarity))}
        new_words = self._word_matrix([self.new_terms[y] for y in free_new], columns).T.tocsr()
        new_weights = np.array([self.new_weights[y] for y in free_new])
        new_positions = np.array(free_new)
        for start in range(0, len(free_old), _BLOCK):
            block = free_old[start : start + _BLOCK]
            old_words = self._word_matrix([self.old_terms[x] for x in block], columns)
            common = (old_words @ new_words).toarray()
            for x, row in zip(block, common, strict=True):
                total = self.old_weights[x] + new_weights
                shared = np.divide(2 * row, total, out=np.zeros_like(row), where=total > 0)
                # Rounded, so that the order of adding fractions cannot decide a tie.
                shared = np.round(shared, 9)
                nearby = np.flatnonzero(shared >= self.weights.least_words)
                if len(nearby) > MAX_CANDIDATES:
                    # Between equals, prefer the ones at about the same place.
                    distance = np.abs(new_positions[nearby] - x)
                    order = np.lexsort((nearby, distance, -shared[nearby]))
                    self.left_out[x] = float(shared[nearby[order[MAX_CANDIDATES]]])
                    nearby = nearby[order[:MAX_CANDIDATES]]
                for column in nearby:
                    y = free_new[int(column)]
                    score = self._link(x, y).score
                    if score >= self.weights.reject:
                        result[x][y] = score
        return result

    def _word_matrix(self, items: list[frozenset[str]], columns: Mapping[str, int]) -> csr_array:
        """One row per requirement. The product of two such matrices weighs the common words."""
        cells = [(row, term) for row, terms in enumerate(items) for term in sorted(terms)]
        data = np.array([math.sqrt(self.rarity[term]) for _, term in cells], dtype=np.float64)
        rows = np.array([row for row, _ in cells], dtype=np.int64)
        places = np.array([columns[term] for _, term in cells], dtype=np.int64)
        return csr_array((data, (rows, places)), shape=(len(items), len(columns)))

    # Evidence

    def _link(self, x: int, y: int) -> Link:
        if (x, y) not in self.links:
            equal = self.old[x].text == self.new[y].text
            signals = Signals(
                words=1.0 if equal else self._shared(x, y),
                context=self._context(x, y),
                values=_overlap(self.old_values[x], self.new_values[y]),
                label=_same_label(self.old[x], self.new[y]),
            )
            # Words leave out numbers, so only equal text settles a match by itself.
            score = 1.0 if equal else self._score(signals)
            self.links[x, y] = Link(x, y, score, signals)
        return self.links[x, y]

    def _score(self, signals: Signals) -> float:
        weights = self.weights
        parts = [
            (weights.words, signals.words),
            (weights.context, signals.context),
            (weights.values, signals.values),
            (weights.label, signals.label),
        ]
        known = [(weight, value) for weight, value in parts if value is not None]
        return sum(weight * value for weight, value in known) / sum(weight for weight, _ in known)

    def _shared(self, x: int, y: int) -> float:
        """Share of words in common, where words that are rare in these documents count more."""
        total = self.old_weights[x] + self.new_weights[y]
        common = self._weight(self.old_terms[x] & self.new_terms[y])
        return min(1.0, 2 * common / total) if total else 0.0

    def _weight(self, terms: Iterable[str]) -> float:
        # Sorted, because the order of adding fractions changes the last digits.
        return sum(self.rarity[term] for term in sorted(terms))

    def _context(self, x: int, y: int) -> float | None:
        """How alike the headings and the neighbours are."""
        found = []
        if self.old_headings[x] or self.new_headings[y]:
            found.append(_overlap(Counter(self.old_headings[x]), Counter(self.new_headings[y])))
        for step in (-1, 1):
            if 0 <= x + step < len(self.old) and 0 <= y + step < len(self.new):
                found.append(self._shared(x + step, y + step))
        known = [value for value in found if value is not None]
        return sum(known) / len(known) if known else None

    # Decisions

    def _splits_and_merges(
        self, assigned: dict[int, int], free_old: list[int], free_new: list[int]
    ) -> list[Alignment]:
        """Find requirements that together say what one requirement of the other version says."""
        partner_of_new = {y: x for x, y in assigned.items()}
        splits = self._parts(assigned, free_new, self.old_terms, self.new_terms)
        merges = self._parts(partner_of_new, free_old, self.new_terms, self.old_terms)
        groups, used_old, used_new = [], set[int](), set[int]()
        for x, parts in sorted(splits.items()):
            groups.append(self._group("split", (x,), parts))
            used_old.add(x)
            used_new.update(parts)
        for y, parts in sorted(merges.items()):
            if y not in used_new and used_old.isdisjoint(parts):
                groups.append(self._group("merge", parts, (y,)))
        return groups

    def _parts(
        self,
        partners: Mapping[int, int],
        available: list[int],
        wholes: Sequence[frozenset[str]],
        pieces: Sequence[frozenset[str]],
    ) -> dict[int, tuple[int, ...]]:
        """For each matched whole, add unmatched pieces that explain words its partner does not."""
        matched = set(partners.values())
        containing: dict[str, list[int]] = defaultdict(list)
        for piece in available:
            if piece not in matched:
                for term in pieces[piece]:
                    containing[term].append(piece)

        offers = []
        for whole, partner in partners.items():
            total = self._weight(wholes[whole])
            if not total or self._from(pieces[partner], wholes[whole]) < self.weights.part:
                continue
            missing = wholes[whole] - pieces[partner]
            nearby = {
                piece
                for term in missing
                if len(containing.get(term, ())) <= MAX_COMMON_WORD
                for piece in containing.get(term, ())
            }
            for piece in nearby:
                gain = self._weight(missing & pieces[piece]) / total
                share = self._from(pieces[piece], wholes[whole])
                if share >= self.weights.part:
                    offers.append((-gain, -share, whole, piece))

        found: dict[int, list[int]] = defaultdict(list)
        explained = {whole: set(pieces[partner]) for whole, partner in partners.items()}
        used: set[int] = set()
        for _, _, whole, piece in sorted(offers):
            fresh = (wholes[whole] & pieces[piece]) - explained[whole]
            enough = self._weight(fresh) / self._weight(wholes[whole]) >= self.weights.gain
            if piece not in used and enough:
                used.add(piece)
                explained[whole] |= pieces[piece]
                found[whole].append(piece)
        return {whole: tuple(sorted([partners[whole], *extra])) for whole, extra in found.items()}

    def _from(self, piece: frozenset[str], whole: frozenset[str]) -> float:
        """Share of the piece's words that come from the whole."""
        total = self._weight(piece)
        return self._weight(piece & whole) / total if total else 0.0

    def _group(self, relation: Relation, old: tuple[int, ...], new: tuple[int, ...]) -> Alignment:
        return Alignment(relation, old, new, tuple(self._link(x, y) for x in old for y in new))

    def _judge(
        self, chosen: Mapping[int, int], open_pairs: Sequence[tuple[int, int, float]]
    ) -> list[Alignment]:
        """Accept a match only if it is good and no other partner is nearly as good."""
        margin = self.weights.margin
        best_of_old: dict[int, float] = defaultdict(float)
        best_of_new: dict[int, float] = defaultdict(float)
        for x, y, score in open_pairs:
            best_of_old[x] = max(best_of_old[x], score)
            best_of_new[y] = max(best_of_new[y], score)
        rival_of_old: dict[int, float] = defaultdict(float)
        rival_of_new: dict[int, float] = defaultdict(float)
        for x, y, score in open_pairs:
            if chosen.get(x) == y:
                continue
            # A rival that clearly belongs to another requirement does not cast doubt.
            if best_of_new[y] <= score + margin:
                rival_of_old[x] = max(rival_of_old[x], score)
            if best_of_old[x] <= score + margin:
                rival_of_new[y] = max(rival_of_new[y], score)
        groups = []
        for x, y in chosen.items():
            link = self._link(x, y)
            close = max(rival_of_old[x], rival_of_new[y]) > link.score - margin
            accepted = link.score >= self.weights.accept and not close
            groups.append(Alignment("same" if accepted else "uncertain", (x,), (y,), (link,)))
        return groups


def _assign(candidates: Mapping[int, Mapping[int, float]], reject: float) -> dict[int, int]:
    """Choose one-to-one pairs with the highest total score."""
    rows = [x for x, scores in candidates.items() if scores]
    if not rows:
        return {}
    columns = {y: n for n, y in enumerate(sorted({y for x in rows for y in candidates[x]}))}
    names = list(columns)
    data, row_index, column_index = [], [], []
    for row, x in enumerate(rows):
        for y, score in candidates[x].items():
            data.append(score)
            row_index.append(row)
            column_index.append(columns[y])
        # A private column that means "no partner", so that a complete assignment always exists.
        data.append(reject / 2)
        row_index.append(row)
        column_index.append(len(columns) + row)
    matrix = csr_array(
        (np.array(data), (np.array(row_index), np.array(column_index))),
        shape=(len(rows), len(columns) + len(rows)),
    )
    chosen_rows, chosen_columns = min_weight_full_bipartite_matching(matrix, maximize=True)
    return {
        rows[int(row)]: names[int(column)]
        for row, column in zip(chosen_rows, chosen_columns, strict=True)
        if column < len(names)
    }


def in_reading_order(groups: Iterable[Alignment]) -> tuple[Alignment, ...]:
    """Follow the new list. Removed requirements follow the one they followed in the old list."""
    present = sorted((group for group in groups if group.new), key=lambda group: group.new)
    home = {x: index for index, group in enumerate(present) for x in group.old}
    removed: dict[int, list[Alignment]] = defaultdict(list)
    absent = {group.old[0]: group for group in groups if not group.new}
    previous = -1
    for x in range(len(home) + len(absent)):
        if x in absent:
            removed[previous].append(absent[x])
        else:
            previous = home[x]
    ordered = removed[-1]
    for index, group in enumerate(present):
        ordered += [group, *removed[index]]
    return tuple(ordered)


def _rarity(documents: Sequence[frozenset[str]]) -> dict[str, float]:
    counts = Counter(term for terms in documents for term in terms)
    return {term: math.log(1 + len(documents) / count) for term, count in counts.items()}


def _values(text: str) -> Counter[tuple[str, object]]:
    """Count each quantity by kind and by amount, so a changed limit still shares its kind."""
    found = find_quantities(text)
    return Counter(
        (item.kind, value)
        for item in found
        for value in (None, (round(item.value, 6), item.high and round(item.high, 6)))
    )


def _overlap[T](first: Counter[T], second: Counter[T]) -> float | None:
    total = first.total() + second.total()
    return 2 * (first & second).total() / total if total else None


def _same_label(first: Requirement, second: Requirement) -> float | None:
    if first.label is None or second.label is None:
        return None
    return float(first.label == second.label)
