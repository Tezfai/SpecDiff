"""Checks that the hand-written LedgerLite answer key agrees with the corpus it describes."""

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

CORPUS = Path(__file__).resolve().parents[2] / "examples" / "ledgerlite"
REPOSITORY = CORPUS / "repo"
KEY: dict[str, Any] = json.loads((CORPUS / "expected.json").read_text(encoding="utf-8"))
CASES: list[dict[str, Any]] = KEY["cases"]

# The vocabulary of the answer key.
RELATIONSHIPS: dict[str, Callable[[int, int], bool]] = {
    # relationship: allowed (v1, v2) requirement counts
    "same": lambda old, new: (old, new) == (1, 1),
    "split": lambda old, new: old == 1 and new > 1,
    "merge": lambda old, new: old > 1 and new == 1,
    "added": lambda old, new: (old, new) == (0, 1),
    "removed": lambda old, new: (old, new) == (1, 0),
}
MATERIALITY = {"material", "non_material", "uncertain"}
CHANGE_TYPES = {
    "threshold_tightened",
    "threshold_relaxed",
    "modality_strengthened",
    "modality_weakened",
    "scope_changed",
    "condition_changed",
    "exception_added",
    "exception_removed",
    "behavior_added",
    "behavior_removed",
    "clarification_only",
}
TRACE_RELATIONSHIPS = {"implements", "tests", "documents"}


def read_lines(path: Path) -> list[str]:
    content = path.read_bytes().decode("utf-8")
    assert "\r" not in content, f"{path} must use LF so that spans are stable"
    return content.split("\n")


def text_at(path: Path, reference: dict[str, Any]) -> str:
    return "\n".join(read_lines(path)[reference["line_start"] - 1 : reference["line_end"]])


def parametrize_cases(cases: list[dict[str, Any]]) -> pytest.MarkDecorator:
    return pytest.mark.parametrize("case", cases, ids=[case["id"] for case in cases])


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_key_lists_every_requirement_with_its_exact_text(version: str) -> None:
    path = CORPUS / KEY["specs"][version]
    section = None
    found: dict[str, dict[str, Any]] = {}
    current: dict[str, Any] = {}
    for number, line in enumerate(read_lines(path), start=1):
        if heading := re.fullmatch(r"## (.+)", line):
            section, current = heading[1], {}
        elif heading := re.fullmatch(r"### (SEC-\d+)", line):
            assert heading[1] not in found, "requirement IDs must be unique within a version"
            current = found[heading[1]] = {"section": section}
        elif line and current:
            current.setdefault("line_start", number)
            current["line_end"] = number

    for requirement in found.values():
        requirement["text"] = text_at(path, requirement)
    assert KEY["requirements"][version] == found


def test_every_requirement_belongs_to_exactly_one_case() -> None:
    for version in ("v1", "v2"):
        used = [requirement for case in CASES for requirement in case[version]]
        assert sorted(used) == sorted(KEY["requirements"][version])


@parametrize_cases(CASES)
def test_alignment_labels_match_the_specs(case: dict[str, Any]) -> None:
    old, new = case["v1"], case["v2"]
    assert RELATIONSHIPS[case["relationship"]](len(old), len(new))

    if case["relationship"] == "same":
        before = KEY["requirements"]["v1"][old[0]]
        after = KEY["requirements"]["v2"][new[0]]
        assert case["renumbered"] == (old != new)
        assert case["moved"] == (before["section"] != after["section"])
        unchanged = before["text"] == after["text"]
        assert unchanged == (case["materiality"] == "non_material" and not case["change_types"])


@parametrize_cases(CASES)
def test_change_labels_are_consistent(case: dict[str, Any]) -> None:
    types = set(case["change_types"])
    assert types <= CHANGE_TYPES
    assert case["materiality"] in MATERIALITY
    assert case["reason"]
    if case["materiality"] == "material":
        assert types and "clarification_only" not in types
    else:
        assert types <= {"clarification_only"}
        assert not case["impacts"], "only a material change can have expected impacts"


@parametrize_cases([case for case in CASES if case["impacts"] or case["not_impacted"]])
def test_artifact_references_resolve_to_exact_text(case: dict[str, Any]) -> None:
    lines: dict[str, set[tuple[str, int]]] = {"impacts": set(), "not_impacted": set()}
    for kind, covered in lines.items():
        for reference in case[kind]:
            path = REPOSITORY / reference["path"]
            assert path.resolve().is_relative_to(REPOSITORY)
            assert reference["text"].strip()
            assert text_at(path, reference) == reference["text"]
            assert reference["reason"]
            if kind == "impacts":
                assert reference["relationship"] in TRACE_RELATIONSHIPS
            numbers = range(reference["line_start"], reference["line_end"] + 1)
            covered |= {(reference["path"], number) for number in numbers}
    assert not lines["impacts"] & lines["not_impacted"]


def test_canonical_change_reaches_code_test_docs_and_config() -> None:
    (case,) = [case for case in CASES if case["v1"] == ["SEC-017"]]
    assert case["v2"] == ["SEC-031"]
    assert case["renumbered"] and case["moved"]
    assert case["facts"] == {
        "duration": {"old_seconds": 3600, "new_seconds": 900},
        "modality": {"old": "recommended", "new": "mandatory"},
    }
    assert {impact["path"] for impact in case["impacts"]} == {
        "app/auth/session.py",
        "tests/test_session_expiry.py",
        "docs/security-controls.md",
        "config/security.yaml",
    }


def test_corpus_covers_the_difficult_cases() -> None:
    assert {case["relationship"] for case in CASES} == set(RELATIONSHIPS)
    assert {case["materiality"] for case in CASES} == MATERIALITY
    v1, v2 = KEY["requirements"]["v1"], KEY["requirements"]["v2"]
    reused = {
        requirement
        for requirement in v1.keys() & v2.keys()
        if not any(requirement in case["v1"] and requirement in case["v2"] for case in CASES)
    }
    assert reused, "at least one ID must be reused for an unrelated requirement"


def test_repository_does_not_reveal_the_answers() -> None:
    files = [path for path in REPOSITORY.rglob("*") if path.is_file()]
    assert files
    for path in files:
        content = path.read_text(encoding="utf-8")
        assert not re.search(r"SEC-\d+|synthetic|stale|outdated|SpecDiff", content, re.IGNORECASE)
