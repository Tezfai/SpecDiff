import random
import time
from pathlib import Path

import pytest

from specdiff.compare.alignment import Alignment, align_requirements
from specdiff.ingest.requirements import Requirement, parse_requirements

SPECS = Path(__file__).resolve().parents[2] / "examples" / "ledgerlite" / "specs"


def requirement(text: str, label: str | None = None, heading: str = "") -> Requirement:
    path = (heading,) if heading else ()
    return Requirement(label, None, path, text, text, 0, len(text), 1, 1)


def requirements(*texts: str) -> list[Requirement]:
    return [requirement(text) for text in texts]


def summary(old: list[Requirement], new: list[Requirement]) -> list[tuple[str, object, object]]:
    return [(group.relation, group.old, group.new) for group in align_requirements(old, new).groups]


def check(old: list[Requirement], new: list[Requirement]) -> tuple[Alignment, ...]:
    """Align and check the rules every result must obey."""
    groups = align_requirements(old, new).groups
    assert sorted(x for group in groups for x in group.old) == list(range(len(old)))
    assert sorted(x for group in groups for x in group.new) == list(range(len(new)))
    for group in groups:
        shape = {
            "same": (1, 1),
            "added": (0, 1),
            "removed": (1, 0),
            "uncertain": (1, 1),
        }.get(group.relation)
        if shape:
            assert (len(group.old), len(group.new)) == shape
        elif group.relation == "split":
            assert len(group.old) == 1 and len(group.new) > 1
        else:
            assert len(group.old) > 1 and len(group.new) == 1
        assert {(link.old, link.new) for link in group.links} == {
            (x, y) for x in group.old for y in group.new
        }
        for link in group.links:
            values = [link.score, *(x for x in link.signals.as_dict().values() if x is not None)]
            assert all(0 <= value <= 1 for value in values)
    return groups


def test_ledgerlite_matches_the_answer_key() -> None:
    old, new = (
        list(
            parse_requirements(
                (SPECS / f"security-v{number}.md").read_bytes(), "markdown"
            ).requirements
        )
        for number in (1, 2)
    )
    found = {
        (
            group.relation,
            " ".join(str(old[x].label) for x in group.old),
            " ".join(str(new[x].label) for x in group.new),
        )
        for group in check(old, new)
    }
    assert found == {
        ("same", "SEC-009", "SEC-009"),
        ("same", "SEC-017", "SEC-031"),
        ("same", "SEC-018", "SEC-018"),
        ("same", "SEC-021", "SEC-021"),
        ("same", "SEC-022", "SEC-022"),
        ("same", "SEC-024", "SEC-024"),
        ("split", "SEC-030", "SEC-040 SEC-041"),
        ("merge", "SEC-025 SEC-026", "SEC-045"),
        ("removed", "SEC-012", ""),
        ("added", "", "SEC-012"),
    }


def test_equal_text_is_the_same_requirement_wherever_it_is() -> None:
    old = [requirement("It shall log errors.", "A-1", "One"), requirement("It shall stop.", "A-2")]
    new = [requirement("It shall stop.", "A-1"), requirement("It shall log errors.", "A-2", "Two")]
    assert summary(old, new) == [("same", (1,), (0,)), ("same", (0,), (1,))]
    assert align_requirements(old, new).groups[0].links[0].score == 1


def test_reused_label_alone_is_not_a_match() -> None:
    old = [requirement("Users shall change their password yearly.", "S-1", "Access")]
    new = [requirement("Backups shall run nightly.", "S-1", "Access")]
    assert summary(old, new) == [("removed", (0,), ()), ("added", (), (0,))]


def test_close_competitors_are_uncertain() -> None:
    old = requirements("The pump shall stop when the tank is full.")
    new = requirements(
        "The pump shall stop when the red tank is full.",
        "The pump shall stop when the blue tank is full.",
    )
    relations = [relation for relation, _, _ in summary(old, new)]
    assert sorted(relations) == ["added", "uncertain"]


def test_the_same_section_decides_between_equal_wordings() -> None:
    old = [requirement("Logs shall be kept for 5 days.", heading="Storage")]
    new = [
        requirement("Logs shall be kept for 9 days.", heading="Billing"),
        requirement("Logs shall be kept for 9 days", heading="Storage"),
    ]
    assert summary(old, new) == [("added", (), (0,)), ("same", (0,), (1,))]


def test_the_same_amount_in_another_unit_decides_between_equal_wordings() -> None:
    old = requirements("Idle sessions end after 60 minutes.")
    new = requirements("Idle sessions end after 5 minutes.", "Idle sessions end after 1 hour.")
    assert summary(old, new) == [("added", (), (0,)), ("same", (0,), (1,))]


def test_a_part_that_repeats_another_part_is_not_in_the_split() -> None:
    old = requirements(
        "Customer records shall be encrypted in primary storage and during transfer."
    )
    new = requirements(
        "Customer records shall be encrypted in primary storage.",
        "Records shall be encrypted during transfer.",
        "Records shall be encrypted during each transfer.",
    )
    assert summary(old, new) == [("split", (0,), (0, 1)), ("added", (), (2,))]


def test_a_requirement_about_something_else_is_not_part_of_a_split() -> None:
    old = requirements("Records shall be encrypted in storage and during transfer.")
    new = requirements(
        "Records shall be encrypted in storage.",
        "Staff shall approve the transfer of office furniture between buildings.",
    )
    assert summary(old, new) == [("same", (0,), (0,)), ("added", (), (1,))]


def test_an_extra_similar_requirement_is_not_a_split() -> None:
    old = requirements("Admins shall use a security key.", "The report shall list all sales.")
    new = requirements(
        "Admins shall use a security key.",
        "Admins shall use a security key on weekends.",
        "The report shall list all sales.",
    )
    assert summary(old, new) == [
        ("same", (0,), (0,)),
        ("added", (), (1,)),
        ("same", (1,), (2,)),
    ]


def test_removed_requirements_stay_next_to_their_old_neighbour() -> None:
    old = requirements("Gone first.", "Log errors.", "Drop caches.", "Send mail.")
    new = requirements("Send mail.", "Paint walls.", "Log errors.")
    assert summary(old, new) == [
        ("removed", (0,), ()),
        ("same", (3,), (0,)),
        ("added", (), (1,)),
        ("same", (1,), (2,)),
        ("removed", (2,), ()),
    ]


def test_removed_negation_is_still_the_same_requirement() -> None:
    old = requirements("The device shall not store the location.", "Logs shall be kept.")
    new = requirements("The device shall store the location.", "Logs shall be kept.")
    assert summary(old, new)[0] == ("same", (0,), (0,))


def test_empty_versions() -> None:
    assert align_requirements([], []).groups == ()
    assert summary(requirements("a"), []) == [("removed", (0,), ())]
    assert summary([], requirements("a")) == [("added", (), (0,))]


def test_requirements_without_usable_words() -> None:
    check(requirements("shall", "...", "60"), requirements("must", "!!!", "61"))


@pytest.mark.parametrize("seed", range(4))
def test_rules_hold_for_random_versions(seed: int) -> None:
    source = random.Random(seed)  # noqa: S311 - test data, not security
    words = [
        "log",
        "logs",
        "user",
        "file",
        "encrypt",
        "encrypted",
        "10 days",
        "2 weeks",
        "not",
        "é",
    ]
    for _ in range(40):
        old, new = (
            [
                requirement(
                    " ".join(source.choices(words, k=source.randint(0, 6))),
                    source.choice([None, "R-1", "R-2"]),
                    source.choice(["", "One", "Two"]),
                )
                for _ in range(source.randint(0, 12))
            ]
            for _ in range(2)
        )
        assert check(old, new) == check(old, new)


def test_requirements_that_differ_only_in_numbers_use_amounts_and_labels() -> None:
    old, new = (
        [
            requirement(f"The service shall answer request {n} within {limit} seconds.", f"R-{n}")
            for n in range(40)
        ]
        for limit in (100, 200)
    )
    assert summary(old, new) == [("same", (n,), (n,)) for n in range(40)]


def test_large_repetitive_documents_finish_and_admit_limits() -> None:
    old, new = (
        requirements(*(f"The service shall answer {word} {n % 50} quickly." for n in range(3000)))
        for word in ("request", "call")
    )
    started = time.perf_counter()
    result = align_requirements(old, new)
    assert time.perf_counter() - started < 20
    assert not result.complete


def test_common_words_do_not_make_an_ordinary_document_incomplete() -> None:
    old, new = (
        requirements(*(f"The service shall {verb} item{n}." for n in range(500)))
        for verb in ("store", "keep")
    )
    result = align_requirements(old, new)
    assert result.complete
    assert {(group.relation, group.old) for group in result.groups} == {
        ("same", (n,)) for n in range(500)
    }
