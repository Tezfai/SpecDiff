"""Compare two whole documents: their requirements, and every other passage of text.

Requirements are matched on their own first, exactly as they are evaluated. Then the other text is
matched, and what is still left of both, because a sentence can gain or lose its obligation word.
Nothing is left out: every passage of both documents is in exactly one row, except headings that did
not change.
"""

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from specdiff.compare.alignment import (
    Alignment,
    Relation,
    align_requirements,
    in_reading_order,
)
from specdiff.compare.changes import Assessment, Verdict, assess_change
from specdiff.compare.clause_numbers import name_by_number, without_number
from specdiff.compare.judgement import can_judge
from specdiff.compare.wording import Part, WordMarker
from specdiff.ingest.formats import SourceFormat
from specdiff.ingest.requirements import (
    ParsedDocument,
    Requirement,
    find_other_text,
)

# What still differs between two passages with the same words.
Detail = Literal["label", "title", "place", "markup"]
Kind = Literal["requirement", "text", "heading"]
# What a row says to a reader. The first two need a person most.
Outcome = Literal[
    "uncertain",  # Perhaps these belong together.
    "unclear",  # They do, but the rules cannot tell whether the meaning changed.
    "material",
    "added",
    "removed",
    "split",
    "merge",
    "reworded",
    "version",  # Only the number or date of the document's own version.
    "details",  # The same words with another label, place, link or format.
    "same",
]

_OUTCOMES: dict[Verdict, Outcome] = {
    "material": "material",
    "non_material": "reworded",
    "uncertain": "unclear",
}
_DATE = (
    r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}[./]\d{1,2}[./]\d{2,4}"
    r"|(?:\d{1,2}(?:st|nd|rd|th)?[ ]+)?[a-z]{3,9}\.?(?:[ ]+\d{1,2}(?:st|nd|rd|th)?,?)?[ ]+\d{4})"
)
# "Effective from" or "valid until" with a date is not here, because it changes what is required.
_VERSION_LINE = re.compile(
    r"(?:(?:document|current)[ ]+)?(?:version|revision|rev\.?|edition)"
    r"(?:[ ]+(?:number|no\.?))?[ ]*[:#]?"
    rf"[ ]*v?\d+(?:\.\d+){{0,3}}(?:[ ,;(\u2013-]+{_DATE}\)?)?"
    r"|(?:last|date)[ ]+(?:updated|modified|revised|changed)(?:[ ]+on)?[ ]*:?"
    rf"[ ]*{_DATE}",
    re.IGNORECASE,
)
_MAX_VERSION_LINE = 80
_MARKER = re.compile(r"^(?:[>#\s]|[-*+]\s|\d+[.)]\s)+")


@dataclass(frozen=True, slots=True)
class Passage:
    kind: Kind
    item: Requirement
    position: int | None  # Among the stored requirements. None for anything else.


@dataclass(frozen=True, slots=True)
class Row:
    """Passages that belong together. The numbers are places in the two lists of passages."""

    group: Alignment
    same_text: bool
    details: tuple[Detail, ...] = ()
    old_parts: tuple[Part, ...] | None = None  # The words that differ. None if equal or too long.
    new_parts: tuple[Part, ...] | None = None
    assessment: Assessment | None = None  # Only for an accepted match of one with one.
    can_ask: bool = False  # Whether a model may be asked, because the rules could not decide.
    is_version_line: bool = False

    @property
    def relation(self) -> Relation:
        return self.group.relation

    @property
    def outcome(self) -> Outcome:
        if self.group.relation != "same":
            return self.group.relation
        if self.same_text:
            return "details" if self.details else "same"
        if self.is_version_line:
            return "version"
        verdict = self.assessment.verdict if self.assessment else "uncertain"
        return _OUTCOMES[verdict]


@dataclass(frozen=True, slots=True)
class ComparedDocuments:
    rows: tuple[Row, ...]
    complete: bool  # False if the documents were too repetitive to check every possible match.


def read_passages(
    document: ParsedDocument, data: bytes, source_format: SourceFormat
) -> tuple[Passage, ...]:
    """Return the whole document in reading order."""
    passages = [
        Passage("requirement", item, position)
        for position, item in enumerate(document.requirements)
    ]
    for other in find_other_text(data, source_format, document.requirements):
        passages.append(Passage("heading" if other.is_heading else "text", other.item, None))
    passages.sort(key=lambda passage: passage.item.char_start)
    items = name_by_number([(passage.item, passage.kind == "heading") for passage in passages])
    return tuple(replace(x, item=item) for x, item in zip(passages, items, strict=True))


def compare_documents(old: Sequence[Passage], new: Sequence[Passage]) -> ComparedDocuments:
    groups: list[Alignment] = []
    complete = True
    for kind in ("requirement", "heading", "text"):
        found = _align(old, new, _places(old, kind), _places(new, kind))
        groups += found[0]
        complete &= found[1]

    for kinds in (("requirement", "text"), ("text", "requirement")):
        left_old = [
            x
            for group in groups
            if group.relation == "removed"
            for x in group.old
            if old[x].kind == kinds[0]
        ]
        left_new = [
            y
            for group in groups
            if group.relation == "added"
            for y in group.new
            if new[y].kind == kinds[1]
        ]
        if left_old and left_new:
            found = _align(old, new, sorted(left_old), sorted(left_new))
            groups = [
                group
                for group in groups
                if not (group.relation == "removed" and group.old[0] in left_old)
                and not (group.relation == "added" and group.new[0] in left_new)
            ]
            groups += found[0]
            complete &= found[1]

    groups = _pair_renamed_headings(groups, old, new)
    groups = _pair_unmarked_headings(groups, old, new)
    renamed = {
        (without_number(old[group.old[0]].item.text), without_number(new[group.new[0]].item.text))
        for group in groups
        if group.relation == "same" and old[group.old[0]].kind == "heading"
    }
    marker = WordMarker()
    rows = [_row(group, old, new, marker, renamed) for group in in_reading_order(groups)]
    return ComparedDocuments(
        tuple(row for row in rows if not _is_plain_heading(row, new)), complete
    )


def _places(passages: Sequence[Passage], kind: str) -> list[int]:
    return [place for place, passage in enumerate(passages) if passage.kind == kind]


def _align(
    old: Sequence[Passage], new: Sequence[Passage], olds: list[int], news: list[int]
) -> tuple[list[Alignment], bool]:
    """Match only the passages at these places, and return groups of places."""
    result = align_requirements([old[x].item for x in olds], [new[y].item for y in news])
    groups = [
        replace(
            group,
            old=tuple(olds[x] for x in group.old),
            new=tuple(news[y] for y in group.new),
            links=tuple(replace(x, old=olds[x.old], new=news[x.new]) for x in group.links),
        )
        for group in result.groups
    ]
    return groups, result.complete


def _pair_unmarked_headings(
    groups: list[Alignment], old: Sequence[Passage], new: Sequence[Passage]
) -> list[Alignment]:
    """Match a heading with an ordinary line that has the same words.

    In some Word files a heading is only a line in bold, and a PDF file does not say what is one.
    """

    def left(relation: str, passages: Sequence[Passage]) -> dict[str, list[int]]:
        found: dict[str, list[int]] = {}
        for group in groups:
            if group.relation == relation:
                for place in group.old + group.new:
                    found.setdefault(passages[place].item.text.upper(), []).append(place)
        return found

    removed, added = left("removed", old), left("added", new)
    pairs = [
        (places[0], added[text][0])
        for text, places in removed.items()
        if len(places) == len(added.get(text, ())) == 1
        and {old[places[0]].kind, new[added[text][0]].kind} == {"heading", "text"}
    ]
    paired = {("removed", x) for x, _ in pairs} | {("added", y) for _, y in pairs}
    return [
        *(group for group in groups if (group.relation, (group.old + group.new)[0]) not in paired),
        *(Alignment("same", (x,), (y,)) for x, y in pairs),
    ]


def _pair_renamed_headings(
    groups: list[Alignment], old: Sequence[Passage], new: Sequence[Passage]
) -> list[Alignment]:
    """Match two headings without common words if most of the text right below them was matched.

    Most of it on both sides, so no heading can be in two pairs. Such a match has no links, because
    nothing in the words of the headings supports it.
    """
    above = _headings_above(old), _headings_above(new)
    sizes = Counter(above[0].values()), Counter(above[1].values())
    shared = Counter(
        (above[0][group.old[0]], above[1][group.new[0]])
        for group in groups
        if group.relation == "same" and group.old[0] in above[0]
    )
    left = {
        (group.relation, place)
        for group in groups
        if group.relation in ("removed", "added")
        for place in group.old + group.new
    }
    pairs = [
        (x, y)
        for (x, y), size in shared.items()
        if 2 * size > max(sizes[0][x], sizes[1][y])
        and ("removed", x) in left
        and ("added", y) in left
    ]
    paired = {("removed", x) for x, _ in pairs} | {("added", y) for _, y in pairs}
    return [
        *(group for group in groups if (group.relation, (group.old + group.new)[0]) not in paired),
        *(Alignment("same", (x,), (y,)) for x, y in pairs),
    ]


def _headings_above(passages: Sequence[Passage]) -> dict[int, int]:
    """The place of the closest heading above each passage that is not a heading itself."""
    found: dict[int, int] = {}
    heading = -1
    for place, passage in enumerate(passages):
        if passage.kind == "heading":
            heading = place
        else:
            found[place] = heading
    return found


def _row(
    group: Alignment,
    old: Sequence[Passage],
    new: Sequence[Passage],
    marker: WordMarker,
    renamed: set[tuple[str, str]],
) -> Row:
    if not len(group.old) == len(group.new) == 1:
        return Row(group, same_text=False)
    before, after = old[group.old[0]], new[group.new[0]]
    if before.item.text == after.item.text or _is_in_capitals(before.item, after.item):
        return Row(
            group,
            same_text=True,
            details=tuple(_details(before, after, renamed)),
            assessment=assess_change(before.item, after.item),
        )
    parts = marker.mark(before.item.text, after.item.text) or (None, None)
    if group.relation != "same":
        return Row(group, same_text=False, old_parts=parts[0], new_parts=parts[1])
    if _is_version_line(before) and _is_version_line(after):
        return Row(
            group,
            same_text=False,
            old_parts=parts[0],
            new_parts=parts[1],
            is_version_line=True,
        )
    assessment = assess_change(before.item, after.item)
    return Row(
        group,
        same_text=False,
        old_parts=parts[0],
        new_parts=parts[1],
        assessment=assessment,
        can_ask=can_ask(before, after, assessment),
    )


def can_ask(before: Passage, after: Passage, assessment: Assessment) -> bool:
    """Whether a model may be asked. A heading asks nothing of anyone, so its meaning is no use."""
    is_heading = "heading" in (before.kind, after.kind)
    return not is_heading and can_judge(before.item, after.item, assessment)


def _is_version_line(passage: Passage) -> bool:
    text = passage.item.text
    return (
        passage.kind == "text"
        and len(text) <= _MAX_VERSION_LINE
        and _VERSION_LINE.fullmatch(text.rstrip(". ")) is not None
    )


def _details(before: Passage, after: Passage, renamed: set[tuple[str, str]]) -> Iterable[Detail]:
    if before.item.label != after.item.label:
        yield "label"
    if before.item.title != after.item.title:
        yield "title"
    # A section that was only renamed did not move what is in it.
    places = tuple(
        without_number(" ".join(side.item.heading_path[-1:])) for side in (before, after)
    )
    if places[0] != places[1] and places not in renamed:
        yield "place"
    if _markup(before.item) != _markup(after.item):
        yield "markup"


def _is_in_capitals(before: Requirement, after: Requirement) -> bool:
    """Whether one side only shows the words of the other in capital letters.

    Word can show text this way without changing it. In a PDF file it then is in capital letters.
    """
    return before.text.upper() == after.text or after.text.upper() == before.text


def _markup(item: Requirement) -> str:
    """The source without its label, list marker and line breaks: links, emphasis and the like."""
    text = " ".join(line for raw in item.source_text.splitlines() if (line := _MARKER.sub("", raw)))
    if item.label is not None:
        text = text.replace(item.label, "", 1)
    return " ".join(text.split())


def _is_plain_heading(row: Row, new: Sequence[Passage]) -> bool:
    """An unchanged heading, which is shown above its rows anyway."""
    return row.same_text and not row.details and new[row.group.new[0]].kind == "heading"
