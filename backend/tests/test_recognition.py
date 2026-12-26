"""Finding the stored document that a new file replaces."""

import pytest

from specdiff.compare.documents import read_passages
from specdiff.compare.recognition import MAX_PASSAGES, Recognition, Sheet, read_sheet, recognize
from specdiff.ingest.requirements import parse_requirements

LEASE = """\
# Lease for apartment {number}

The rent is {rent} dollars per month.
The tenant may not keep pets.
The landlord gives 24 hours' notice before a visit.
The tenant repaints the walls white before moving out.
"""
POLICY = """\
# Privacy policy

We collect your name and your email address.

We keep account data for 30 days.

We never sell personal data.
"""


def sheet(text: str, name: str = "file.md") -> Sheet:
    data = text.replace(".\n", ".\n\n").encode()
    document = parse_requirements(data, "markdown")
    return read_sheet(read_passages(document, data, "markdown"), name)


def lease(number: int, rent: int = 900) -> str:
    return LEASE.format(number=number, rent=rent)


def summary(found: Recognition) -> tuple[str, list[int]]:
    return found.decision, [item.place for item in found.candidates]


def test_a_new_version_is_matched_whatever_its_file_name() -> None:
    stored = [sheet(lease(7), "lease.md"), sheet(POLICY, "privacy.md")]
    changed = sheet(POLICY.replace("30 days", "365 days"), "lease.md")
    found = recognize(changed, stored)
    assert summary(found) == ("match", [1])
    assert (found.candidates[0].shared, found.candidates[0].total) == (3, 3)
    assert found.candidates[0].same_name


def test_nothing_alike_and_nothing_stored() -> None:
    assert recognize(sheet(POLICY), []) == Recognition("new", ())
    assert summary(recognize(sheet(POLICY), [sheet(lease(7))])) == ("new", [])


def test_the_title_tells_two_documents_of_one_template_apart() -> None:
    stored = [sheet(lease(7), "a.md"), sheet(lease(12), "b.md")]
    assert summary(recognize(sheet(lease(12, 950)), stored)) == ("match", [1, 0])


def test_the_same_title_with_little_shared_text_is_a_question() -> None:
    mostly_new = POLICY.replace("We collect your name and your email address.", "Ask us anything.")
    mostly_new = mostly_new.replace(
        "We never sell personal data.", "Cameras watch the parking lot."
    )
    found = recognize(sheet(mostly_new), [sheet(POLICY)])
    assert summary(found) == ("unsure", [0])
    assert found.candidates[0].same_name
    assert (found.candidates[0].shared, found.candidates[0].total) == (1, 3)


@pytest.mark.parametrize("stored", [(7,), (7, 12)])
def test_another_document_of_the_same_template_is_never_a_match(stored: tuple[int, ...]) -> None:
    # Even the file name is the same. Only a person can tell what this is.
    found = recognize(sheet(lease(15)), [sheet(lease(number)) for number in stored])
    assert found.decision == "unsure"
    assert not any(item.same_name for item in found.candidates)


def test_two_equal_documents_are_a_question() -> None:
    assert recognize(sheet(POLICY), [sheet(POLICY), sheet(POLICY)]).decision == "unsure"


def test_a_name_alone_is_not_enough() -> None:
    other = "# Privacy policy\n\nCameras watch the parking lot.\n\nGuests get a badge.\n"
    assert recognize(sheet(other, "privacy.md"), [sheet(POLICY, "privacy.md")]).decision == "new"


@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ("Travel policy", "Travel policy 2027", True),
        ("Travel policy v2 (final)", "Travel policy, draft", True),
        ("Travel policy", "Travel and expense policy", True),
        ("Travel policy Spain", "Travel policy France", False),
        ("Lease for apartment 7", "Lease for apartment 15", False),
    ],
)
def test_names(first: str, second: str, same: bool) -> None:
    texts = [POLICY.replace("Privacy policy", title) for title in (first, second)]
    found = recognize(sheet(texts[1], "x.md"), [sheet(texts[0], "y.md")])
    assert found.candidates[0].same_name is same
    assert found.decision == ("match" if same else "unsure")


def test_the_file_name_helps_only_without_a_title() -> None:
    body = "\n".join(f"The team keeps list {word} in the office, and " + "x " * 60 for word in "ab")
    stored = [sheet(body, "office-lists.md")]
    assert stored[0].title is None
    assert recognize(sheet(body, "office-lists-v2.md"), stored).decision == "match"
    assert recognize(sheet(body, "notes.md"), stored).decision == "unsure"


def test_empty_and_very_long_documents() -> None:
    assert recognize(sheet(""), [sheet(""), sheet(POLICY)]).decision == "new"
    many = "# Big\n\n" + "\n\n".join(f"Rule word{number} applies" for number in range(3_000))
    assert len(sheet(many).passages) == MAX_PASSAGES
    assert recognize(sheet(many), [sheet(many)]).decision == "match"
