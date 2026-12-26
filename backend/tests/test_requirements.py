import json
from pathlib import Path

import pytest

from specdiff.ingest.formats import InvalidDocumentError, SourceFormat
from specdiff.ingest.requirements import ParsedDocument, parse_requirements

CORPUS = Path(__file__).resolve().parents[2] / "examples" / "ledgerlite"


def parse(source: str, source_format: SourceFormat = "markdown") -> ParsedDocument:
    """Parse and check the rules every result must obey."""
    data = source.encode("utf-8")
    document = parse_requirements(data, source_format)
    decoded = data.decode("utf-8")
    previous_end = 0
    for item in document.requirements:
        assert decoded[item.char_start : item.char_end] == item.source_text
        assert item.source_text and item.source_text == item.source_text.strip()
        assert item.char_start >= previous_end, "requirements are ordered and never overlap"
        previous_end = item.char_end
    return document


def labels(document: ParsedDocument) -> list[str | None]:
    return [item.label for item in document.requirements]


def texts(document: ParsedDocument) -> list[str]:
    return [item.text for item in document.requirements]


def issues(document: ParsedDocument) -> list[tuple[str, int]]:
    return [(issue.kind, issue.line) for issue in document.issues]


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_ledgerlite_matches_the_answer_key(version: str) -> None:
    key = json.loads((CORPUS / "expected.json").read_text(encoding="utf-8"))
    document = parse((CORPUS / key["specs"][version]).read_bytes().decode("utf-8"))

    found = [
        {
            "label": item.label,
            "section": item.heading_path[-1],
            "line_start": item.line_start,
            "line_end": item.line_end,
            "text": item.source_text,
        }
        for item in document.requirements
    ]
    assert found == [
        {"label": label, **item} for label, item in key["requirements"][version].items()
    ]
    assert document.issues == ()


def test_heading_path_lists_every_enclosing_heading() -> None:
    document = parse("# Spec\n\n## Auth\n\n### Web\n\n- It shall A.\n\n## Audit\n\n- It shall B.\n")
    assert [item.heading_path for item in document.requirements] == [
        ("Spec", "Auth", "Web"),
        ("Spec", "Audit"),
    ]


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_newline_style_changes_offsets_but_not_meaning(newline: str) -> None:
    source = "# S\n\n### SEC-1\n\nSessions shall expire after\n15 minutes.\n".replace("\n", newline)
    (item,) = parse(source).requirements
    assert item.source_text == f"Sessions shall expire after{newline}15 minutes."
    assert item.text == "Sessions shall expire after 15 minutes."
    assert (item.line_start, item.line_end) == (5, 6)


def test_offsets_count_characters_after_non_ascii_text() -> None:
    source = "# Sécurité 🔐\n\nIntroduction e\u0301\u2028same line\n\n- Le système 🔑 shall lock.\n"
    (item,) = parse(source).requirements
    assert item.char_start == source.index("- Le")
    assert item.line_start == 5
    assert item.text == "Le système 🔑 shall lock."


def test_byte_order_mark_does_not_hide_the_first_heading() -> None:
    (item,) = parse("\ufeff# Spec\n\nIt shall work.\n").requirements
    assert item.heading_path == ("Spec",)
    (item,) = parse("\ufeffIt shall work.").requirements
    assert (item.char_start, item.source_text) == (1, "It shall work.")


@pytest.mark.parametrize(
    ("line", "label", "text"),
    [
        ("SEC-017: Sessions shall end.", "SEC-017", "Sessions shall end."),
        ("**SEC-017** Sessions shall end.", "SEC-017", "Sessions shall end."),
        ("**SEC-017:** Sessions shall end.", "SEC-017", "Sessions shall end."),
        ("[SEC-017] Sessions shall end.", "SEC-017", "Sessions shall end."),
        ("SEC-017 \u2013 Sessions shall end.", "SEC-017", "Sessions shall end."),
        ("APP-SEC-3.2. Sessions shall end.", "APP-SEC-3.2", "Sessions shall end."),
        ("R17 Sessions shall end.", "R17", "Sessions shall end."),
        ("REQ_4: Encrypt backups.", "REQ_4", "Encrypt backups."),
        # Names that look like labels but begin the sentence.
        ("SHA-256 shall be used.", None, "SHA-256 shall be used."),
        ("TLS-1.3 is required.", None, "TLS-1.3 is required."),
    ],
)
def test_labels_are_separated_from_text(line: str, label: str | None, text: str) -> None:
    for source in (line, f"- {line}", f"1. {line}"):
        (item,) = parse(source).requirements
        assert (item.label, item.text) == (label, text)


@pytest.mark.parametrize(
    "sentence",
    [
        "It must work.",
        "It SHALL work.",
        "It should work.",
        "It may work.",
        "It mustn't fail.",
        "A key is required.",
        "A key is recommended.",
        "A key is optional.",
    ],
)
def test_unlabeled_obligations_are_found_in_prose_and_lists(sentence: str) -> None:
    assert texts(parse(f"{sentence}\n\n- {sentence}\n")) == [sentence, sentence]


def test_text_without_label_or_obligation_is_ignored() -> None:
    document = parse("# Overview\n\nPublished May 2026.\n\n- A list of goals\n\nMaybe later.\n")
    assert document.requirements == ()
    assert document.issues == ()


def test_heading_title_is_kept() -> None:
    (item,) = parse("### SEC-1: Idle timeout\n\nSessions shall end.\n").requirements
    assert (item.label, item.title, item.text) == ("SEC-1", "Idle timeout", "Sessions shall end.")


def test_obligation_in_a_labeled_heading_is_part_of_the_requirement() -> None:
    document = parse(
        "## SEC-1 Sessions shall end\n\nWithin 5 minutes.\n\n## SEC-2 Encrypt backups\n"
    )
    assert labels(document) == ["SEC-1", "SEC-2"]
    assert texts(document) == ["Sessions shall end Within 5 minutes.", "Encrypt backups"]
    assert document.requirements[0].source_text.startswith("## SEC-1")


def test_labeled_group_heading_is_context_not_a_requirement() -> None:
    document = parse("## SEC-1 Sessions\n\n### SEC-1.1\n\nThey shall end.\n")
    (item,) = document.requirements
    assert (item.label, item.heading_path) == ("SEC-1.1", ("SEC-1 Sessions",))
    assert document.issues == ()


def test_labeled_heading_includes_its_whole_body() -> None:
    body = "The system shall:\n\n- encrypt records\n- log access\n\n```\nkey = 1\n```"
    document = parse(f"### SEC-1\n\n{body}\n\n---\n\n### SEC-2\n\nIt shall B.\n")
    assert labels(document) == ["SEC-1", "SEC-2"]
    assert document.requirements[0].source_text == body


def test_sentence_introducing_a_list_keeps_the_list() -> None:
    document = parse("The system shall:\n\n- encrypt records\n- log access\n\nUnrelated text.\n")
    assert texts(document) == ["The system shall: encrypt records log access"]


def test_nested_list_stays_with_its_parent_requirement() -> None:
    document = parse(
        "- Sessions\n  - shall end:\n    - on logout\n    - on lock\n  - shall be logged\n"
    )
    assert texts(document) == ["shall end: on logout on lock", "shall be logged"]


def test_nested_labels_become_separate_requirements() -> None:
    source = (
        "- SEC-1: The system shall log.\n  - SEC-1.1: Rotate keys.\n"
        "  - Keys shall be long.\n- SEC-2: Stop.\n"
    )
    document = parse(source)
    assert labels(document) == ["SEC-1", "SEC-1.1", None, "SEC-2"]
    assert texts(document)[0] == "The system shall log."


def test_table_rows() -> None:
    document = parse(
        "| ID | Requirement |\n|---|---|\n"
        "| SEC-1 | Encrypt backups |\n| | Keys shall rotate |\n| Owner | Sam |\n"
    )
    assert labels(document) == ["SEC-1", None]
    assert texts(document) == ["Encrypt backups", "Keys shall rotate"]
    assert document.requirements[0].source_text == "| SEC-1 | Encrypt backups |"
    assert document.requirements[0].line_start == 3


def test_adjacent_labeled_lines_are_separate_requirements() -> None:
    document = parse("SEC-1: It shall `A`.\nSEC-2: It shall B\non two lines.\nSEC-3: C.\n")
    assert labels(document) == ["SEC-1", "SEC-2", "SEC-3"]
    assert texts(document) == ["It shall A.", "It shall B on two lines.", "C."]


def test_wrapped_reference_to_another_requirement_does_not_split() -> None:
    document = parse("Sessions shall end as described in\nSEC-2: Timeouts.\n")
    assert labels(document) == [None]


def test_code_blocks_and_front_matter_are_ignored() -> None:
    document = parse(
        "---\ntitle: Spec\nowner: Sam\n---\n\n# Auth\n\n"
        "```text\nSEC-9: It shall fail.\n```\n\n    It must fail.\n\nIt shall work.\n"
    )
    (item,) = document.requirements
    assert (item.heading_path, item.text) == (("Auth",), "It shall work.")
    assert document.issues == ()


def test_section_between_rules_is_not_mistaken_for_front_matter() -> None:
    assert texts(parse("---\n\nIt shall A.\n\n---\n\nIt shall B.\n")) == [
        "It shall A.",
        "It shall B.",
    ]
    assert issues(parse("---\nSEC-1: It shall A.\n---\n")) == [("skipped_text", 2)]


def test_label_with_punctuation_may_be_followed_by_lowercase() -> None:
    (item,) = parse("SEC-1: sessions shall end.\n").requirements
    assert (item.label, item.text) == ("SEC-1", "sessions shall end.")


def test_plain_text_treats_indentation_and_symbols_literally() -> None:
    source = "Overview\n\n    SEC-1: The *_id* field shall be `set`.\n"
    (item,) = parse(source, "text").requirements
    assert (item.label, item.text) == ("SEC-1", "The *_id* field shall be `set`.")
    assert parse(source, "markdown").requirements == ()


def test_duplicate_labels_are_kept_and_reported() -> None:
    document = parse("- SEC-1: It shall A.\n- SEC-1: It shall B.\n")
    assert labels(document) == ["SEC-1", "SEC-1"]
    assert issues(document) == [("duplicate_label", 2)]


@pytest.mark.parametrize("body", ["", "\n\x0b\n"])
def test_labeled_heading_without_text_is_reported(body: str) -> None:
    document = parse(f"### SEC-1\n{body}\n### SEC-2\n\nIt shall B.\n")
    assert labels(document) == ["SEC-2"]
    assert [issue.kind for issue in document.issues] == ["empty_requirement"]


@pytest.mark.parametrize(
    ("source", "line"),
    [
        ("# Sessions shall expire\n", 1),
        ("Intro\n\n<div>\nIt shall work.\n</div>\n", 4),
        ("| It shall work |\n|---|\n| x |\n", 1),
    ],
)
def test_possible_requirements_that_cannot_be_used_are_reported(source: str, line: int) -> None:
    document = parse(source)
    assert document.requirements == ()
    assert issues(document) == [("skipped_text", line)]


def test_nothing_is_lost_when_nesting_exceeds_the_library_limit() -> None:
    lines = ["  " * depth + f"- It shall do {depth}." for depth in range(30)]
    document = parse("# S\n\n- Goals\n" + "\n".join("  " + line for line in lines))
    covered = {
        line for item in document.requirements for line in range(item.line_start, item.line_end + 1)
    }
    assert covered | {line for _, line in issues(document)} == set(range(4, 34))


@pytest.mark.parametrize("source", ["", "\n\n", "\ufeff", "# Only a heading\n"])
def test_documents_without_requirements(source: str) -> None:
    assert parse(source) == ParsedDocument(requirements=(), issues=())


@pytest.mark.parametrize("data", [b"It shall \xff fail", "It shall fail".encode("utf-16"), b"a\0b"])
def test_input_that_is_not_utf8_text_is_rejected(data: bytes) -> None:
    with pytest.raises(InvalidDocumentError):
        parse_requirements(data, "markdown")
