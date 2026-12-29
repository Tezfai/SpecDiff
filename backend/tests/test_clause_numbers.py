import pytest

from specdiff.compare.documents import ComparedDocuments, Passage, compare_documents, read_passages
from specdiff.ingest.formats import SourceFormat
from specdiff.ingest.requirements import parse_requirements


def read(text: str, source_format: SourceFormat = "text") -> tuple[Passage, ...]:
    data = text.encode()
    return read_passages(parse_requirements(data, source_format), data, source_format)


def names(text: str) -> list[tuple[str | None, str]]:
    return [(x.item.label, x.item.text) for x in read(text)]


def compare(old: str, new: str) -> ComparedDocuments:
    return compare_documents(read(old), read(new))


AGREEMENT = """1.1 The supplier shall keep records for 5 years.

1.2 This is the second clause.

2.1 Goods shall arrive within 5 days.

2.2 The buyer shall inspect the goods.
"""


def test_a_typed_number_is_a_name() -> None:
    assert names(AGREEMENT) == [
        ("1.1", "The supplier shall keep records for 5 years."),
        ("1.2", "This is the second clause."),
        ("2.1", "Goods shall arrive within 5 days."),
        ("2.2", "The buyer shall inspect the goods."),
    ]


def test_a_new_clause_does_not_change_the_ones_below() -> None:
    old = "1.1 A shall lead.\n\n1.2 B shall wait 5 days.\n\n1.3 C shall pay.\n\n1.4 D is free.\n"
    new = (
        "1.1 A shall lead.\n\n1.2 X shall sign.\n\n1.3 B shall wait 5 days.\n\n"
        "1.4 C shall pay.\n\n1.5 D is free.\n"
    )
    rows = compare(old, new).rows
    assert [(row.outcome, row.details) for row in rows] == [
        ("same", ()),
        ("added", ()),
        ("details", ("label",)),
        ("details", ("label",)),
        ("details", ("label",)),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "3.5 GB of memory shall be free.",
        "1.1 The only clause with a number shall stay as it is.",
        "1.0\t1 May 2025\tFirst.\n\n1.1\t1 June 2025\tFixed.\n\n1.2\t1 July 2025\tFixed.",
        "2.5 Volts shall be used.\n\n3.5 Volts shall be allowed.\n\n4.5 Volts shall be refused.",
    ],
)
def test_an_amount_is_not_a_name(text: str) -> None:
    assert all(label is None for label, _ in names(text))


def test_an_amount_between_clauses_keeps_its_place_in_the_text() -> None:
    text = (
        "1.1 A shall lead.\n\n1.2 B shall wait.\n\n1.3 C shall pay.\n\n"
        "3.5 GB shall be free.\n\n1.4 D shall end.\n"
    )
    assert names(text)[3:] == [(None, "3.5 GB shall be free."), ("1.4", "D shall end.")]


def test_a_changed_amount_below_a_number_is_still_found_at_its_exact_place() -> None:
    old = "1.1 A shall lead.\n\n1.2 B shall wait.\n\n1.3 C shall pay within 3 days.\n"
    new = old.replace("3 days", "4 days")
    row = compare(old, new).rows[-1]
    assert row.outcome == "material" and row.assessment is not None
    quote = row.assessment.differences[0].old
    assert quote is not None and old[quote.char_start : quote.char_end] == quote.text


def test_a_section_that_only_got_another_number_did_not_move() -> None:
    old = "# 1. Scope\n\nAll staff.\n\n# 2. Rules\n\nStaff shall sign.\n\n# 3. End\n\nBye.\n"
    new = old.replace("# 2.", "# 2. New\n\nHello there.\n\n# 3.").replace("# 3. End", "# 4. End")
    result = compare_documents(read(old, "markdown"), read(new, "markdown"))
    assert {row.outcome for row in result.rows} == {"same", "details", "added"}
    assert not any("place" in row.details for row in result.rows)
