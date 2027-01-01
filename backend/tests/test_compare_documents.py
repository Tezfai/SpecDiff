"""A comparison covers whole documents, so that no changed line can go unseen."""

import random
import re
from pathlib import Path

import pytest

from specdiff.compare.documents import ComparedDocuments, Passage, compare_documents, read_passages
from specdiff.ingest.formats import SourceFormat
from specdiff.ingest.requirements import find_other_text, parse_requirements

ROOT = Path(__file__).resolve().parents[2]
DOCUMENTS = sorted(
    [*(ROOT / "evals").glob("*/**/*.md"), *(ROOT / "examples/ledgerlite/specs").glob("*.md")]
)
POLICY = """\
---
title: Privacy
owner: Legal
---

# Privacy policy

We keep your data for 30 days. This helps us
answer questions.

## Sharing

| Who | Why |
|-----|-----|
| Bank | Payments |

- We never sell data.
- We share it with [partners](https://example.com/a).

Staff must report a breach.

```text
contact: privacy@example.com
```

[terms]: https://example.com/terms
"""


def read(text: str, source_format: SourceFormat = "markdown") -> tuple[Passage, ...]:
    data = text.encode()
    return read_passages(parse_requirements(data, source_format), data, source_format)


Shown = tuple[str, str, str, tuple[str, ...]]


def compare(old: str, new: str) -> tuple[list[Shown], bool]:
    before, after = read(old), read(new)
    result = compare_documents(before, after)
    shown: list[Shown] = [
        (
            row.relation,
            " + ".join(before[x].item.text for x in row.group.old),
            " + ".join(after[y].item.text for y in row.group.new),
            row.details,
        )
        for row in result.rows
        if not row.same_text or row.details
    ]
    return shown, result.complete


def test_every_line_with_words_is_somewhere() -> None:
    texts = [(item.kind, item.item.text) for item in read(POLICY)]
    assert texts == [
        ("text", "title: Privacy owner: Legal"),
        ("heading", "Privacy policy"),
        ("text", "We keep your data for 30 days. This helps us answer questions."),
        ("heading", "Sharing"),
        ("text", "Who Why"),
        ("text", "Bank Payments"),
        ("text", "We never sell data."),
        ("text", "We share it with partners."),
        ("requirement", "Staff must report a breach."),
        ("text", "contact: privacy@example.com"),
        ("text", "[terms]: https://example.com/terms"),
    ]


@pytest.mark.parametrize("source_format", ["markdown", "text"])
@pytest.mark.parametrize("path", DOCUMENTS, ids=lambda path: f"{path.parent.name}-{path.stem}")
def test_passages_of_real_files(path: Path, source_format: SourceFormat) -> None:
    text = path.read_bytes().decode()
    data = text.encode()
    requirements = parse_requirements(data, source_format).requirements
    lines = re.split(r"\r\n|\r|\n", text)
    seen: list[int] = []
    for passage in read(text, source_format):
        item = passage.item
        assert text[item.char_start : item.char_end] == item.source_text
        seen += range(item.line_start, item.line_end + 1)
    assert len(seen) == len(set(seen))  # No line is in two passages.
    labels = {item.label for item in requirements}
    for number, line in enumerate(lines, 1):
        if re.search(r"[^\W_]", line) and number not in seen:
            assert line.startswith("#") and line.split()[1] in labels


def test_headings_above_other_text() -> None:
    found = find_other_text(b"# A\n\none\n\n## B\n\ntwo\n\n# C\n\nthree\n", "markdown", ())
    assert [(x.item.text, x.item.heading_path) for x in found] == [
        ("A", ()),
        ("one", ("A",)),
        ("B", ("A",)),
        ("two", ("A", "B")),
        ("C", ()),
        ("three", ("C",)),
    ]


def test_a_change_without_an_obligation_word_is_found() -> None:
    before, after = read(POLICY), read(POLICY.replace("30 days", "365 days"))
    changed = [row for row in compare_documents(before, after).rows if not row.same_text]
    assert len(changed) == 1
    assessment = changed[0].assessment
    assert assessment is not None
    assert assessment.verdict == "material"
    (difference,) = assessment.differences
    assert difference.old and difference.new
    assert (difference.old.text, difference.new.text) == ("30 days", "365 days")
    assert difference.direction == "higher"
    assert not changed[0].can_ask  # The text is not stored on its own, so no model can be asked.


def test_a_requirement_that_becomes_plain_text_is_matched() -> None:
    shown, _ = compare(
        "Users shall change their password every 90 days.\n",
        "Users change their password every 90 days.\n",
    )
    assert shown == [
        (
            "same",
            "Users shall change their password every 90 days.",
            "Users change their password every 90 days.",
            (),
        )
    ]
    assert compare(shown[0][2], shown[0][1])[0][0][0] == "same"


@pytest.mark.parametrize(
    ("old", "new", "details"),
    [
        ("- A-1: Staff must knock.", "- A-2: Staff must knock.", ("label",)),
        ("## A-1 Doors\n\nKnock.", "## A-1 Gates\n\nKnock.", ("title",)),
        ("See [terms](https://a.example).", "See [terms](https://b.example).", ("markup",)),
        ("Staff **must** knock.", "Staff must knock.", ("markup",)),
        ("1. Staff must knock.", "2. Staff must knock.", ()),
        ("Staff must\nknock.", "Staff must knock.", ()),
    ],
)
def test_same_words_with_other_details(old: str, new: str, details: tuple[str, ...]) -> None:
    shown, _ = compare(old, new)
    assert [item[3] for item in shown] == ([details] if details else [])


def test_moving_to_another_section_is_shown_but_renaming_the_section_is_not_moving() -> None:
    old = "# Guests\n\nVisitors sign the book.\n\n# Staff\n\nPeople carry a badge.\n"
    moved = "# Guests\n\n# Staff\n\nPeople carry a badge.\n\nVisitors sign the book.\n"
    assert compare(old, moved)[0] == [
        ("same", "Visitors sign the book.", "Visitors sign the book.", ("place",))
    ]
    renamed = old.replace("# Guests", "# Guests and visitors")
    assert compare(old, renamed)[0] == [("same", "Guests", "Guests and visitors", ())]


def test_a_section_with_a_completely_new_name_is_recognized_by_its_text() -> None:
    old = "# Hours\n\nWork starts at nine.\n\nLunch is at noon.\n\nShops close early.\n"
    renamed = old.replace("# Hours", "# Availability")
    assert compare(old, renamed)[0] == [("same", "Hours", "Availability", ())]
    # Half of the text is not enough, on either side.
    half = "# Availability\n\nWork starts at nine.\n\nBring your own cup.\n"
    for before, after in ((old, half), (half, old)):
        shown = [item[:3] for item in compare(before, after)[0]]
        names = [text.split("\n")[0].removeprefix("# ") for text in (before, after)]
        assert ("removed", names[0], "") in shown
        assert ("added", "", names[1]) in shown
    # Text below another heading says nothing about this one.
    swapped = "# Availability\n\nBring your own cup.\n\n# Hours\n\nWork starts at nine.\n"
    assert ("added", "", "Availability") in [item[:3] for item in compare(old, swapped)[0]]


def test_a_heading_that_was_only_a_bold_line_is_the_same_line() -> None:
    old = read("# Policy\n\nRevision history\n\nFirst issue.\n\nContents\n\nNone.\n\nContents\n")
    new = read("# Policy\n\n## Revision history\n\nFirst issue.\n\n## Contents\n\nNone.\n")
    rows = {
        (tuple(old[x].item.text for x in row.group.old), row.relation)
        for row in compare_documents(old, new).rows
    }
    assert (("Revision history",), "removed") not in rows
    # Two lines could be this heading, so nobody can say which one it was.
    assert (("Contents",), "removed") in rows


@pytest.mark.parametrize(
    ("old", "new", "outcome"),
    [
        ("Delivery terms", "DELIVERY TERMS", "details"),
        ("DOORS MUST BE LOCKED.", "Doors must be locked.", "details"),
        ("Tell it to change.", "Tell IT to change.", "unclear"),  # Another word, perhaps.
        ("Delivery terms", "DELIVERY TERM", "unclear"),
    ],
)
def test_text_that_is_only_shown_in_capitals_did_not_change(
    old: str, new: str, outcome: str
) -> None:
    rows = compare_documents(read(old), read(new)).rows
    assert [row.outcome for row in rows] == [outcome]


def test_outcomes_and_who_may_ask_a_model() -> None:
    """Any sentence and table row that the rules leave open, but no heading."""
    old = (
        "Staff must answer soon.\n\nGuests wait in a good room.\n\n"
        "**Bikes** go outside.\n\n# Our bikes\n\n| Item | Place |\n|---|---|\n| Bags | Shelf |\n"
    )
    new = (
        "Staff must answer promptly.\n\nGuests wait in a nice room.\n\n"
        "Bikes go outside.\n\n# Our vans\n\n| Item | Place |\n|---|---|\n| Bags | Cupboard |\n"
    )
    rows = compare_documents(read(old), read(new)).rows
    assert [(row.outcome, row.can_ask) for row in rows if row.outcome != "same"] == [
        ("unclear", True),
        ("unclear", True),
        ("details", False),
        ("unclear", False),  # The heading.
        ("unclear", True),
    ]


def test_a_model_is_not_asked_about_a_sentence_that_became_two() -> None:
    old = "A report is prepared after every incident and shared with the management team.\n"
    new = (
        "A report is prepared after every incident.\n\n"
        "The report is shared with the management team.\n"
    )
    rows = compare_documents(read(old), read(new)).rows
    assert [(row.outcome, row.can_ask) for row in rows] == [("split", False)]


def test_empty_documents() -> None:
    assert compare_documents((), ()) == ComparedDocuments((), complete=True)
    assert [item[0] for item in compare("", "One line.")[0]] == ["added"]
    assert [item[0] for item in compare("One line.", "")[0]] == ["removed"]


@pytest.mark.parametrize("seed", range(60))
def test_no_edited_line_goes_unseen(seed: int) -> None:
    """Edit random lines, and check that a row that is not `unchanged` holds each of them."""
    chance = random.Random(seed)  # noqa: S311 - not used for security
    text = chance.choice([POLICY, *(path.read_text(encoding="utf-8") for path in DOCUMENTS)])
    old = text.split("\n")
    new, edited = [], []
    for line in old:
        action = chance.random()
        words = [match.span() for match in re.finditer(r"[^\W_]+", line)]
        if words and action < 0.15:
            start, end = chance.choice(words)
            line = f"{line[:start]}changed{seed}{line[end:]}"
            edited.append(line)
        elif words and action < 0.2:
            continue
        new.append(line)
    before, after = read("\n".join(old)), read("\n".join(new))
    result = compare_documents(before, after)

    used = [[], []]  # type: list[list[int]]
    shown: set[int] = set()
    for row in result.rows:
        used[0] += row.group.old
        used[1] += row.group.new
        if not row.same_text or row.details:
            for y in row.group.new:
                shown |= set(range(after[y].item.line_start, after[y].item.line_end + 1))
                if after[y].item.label:  # The heading that names it may be above.
                    shown |= {
                        number
                        for number, line in enumerate(new, 1)
                        if line.startswith("#") and after[y].item.label in line.split()
                    }
    for places, passages in zip(used, (before, after), strict=True):
        assert len(places) == len(set(places))
        left = [passages[x].kind for x in range(len(passages)) if x not in places]
        assert set(left) <= {"heading"}
    for number, line in enumerate(new, 1):
        if line in edited:
            assert number in shown, line


@pytest.mark.parametrize(
    ("old", "new", "outcome"),
    [
        ("Version 1", "Version 2", "version"),
        ("Document version: 1.4", "Document version: 2.0.", "version"),
        ("Rev. 3 (2025-01-31)", "Rev. 4 (2026-02-01)", "version"),
        ("Last updated: 3 May 2025", "Last updated: 12 June 2026", "version"),
        ("Last modified on May 3, 2025", "Last modified on June 12, 2026", "version"),
        # These change what applies, or say more than which version this is.
        ("Effective date: 3 May 2025", "Effective date: 12 June 2026", "material"),
        ("Version 1 applies to 10 sites", "Version 2 applies to 10 sites", "material"),
        ("Keep 2 copies", "Keep 3 copies", "material"),
        ("Version 1 shall be used", "Version 2 shall be used", "material"),
    ],
)
def test_a_new_version_number_is_not_a_changed_rule(old: str, new: str, outcome: str) -> None:
    body = "\n\nStaff must report a breach.\n"
    result = compare_documents(read(f"# Policy\n\n{old}{body}"), read(f"# Policy\n\n{new}{body}"))
    (row,) = [row for row in result.rows if row.outcome != "same"]
    assert row.outcome == outcome
    assert row.old_parts is not None, "the words that differ are marked in any case"
