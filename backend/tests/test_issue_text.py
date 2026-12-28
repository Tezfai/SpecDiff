"""The first text of an issue, also with words that want to do something on GitHub."""

import re

import pytest

from specdiff.compare.impact import Change
from specdiff.compare.issue_text import (
    MAX_BODY,
    MAX_TITLE,
    AffectedPlace,
    Code,
    IssueText,
    write_issue,
)

COMMIT = "a" * 40
CODE = Code(COMMIT, "https://github.com/acme/shop")
CHANGE = Change(
    ("Sessions shall end after 60 minutes.",), ("Sessions shall end after 15 minutes.",), ("Login",)
)


def write(
    change: Change = CHANGE,
    document: str = "Security rules",
    places: tuple[AffectedPlace, ...] = (AffectedPlace("app/session.py", 3, 9),),
    code: Code = CODE,
    labels: tuple[str, ...] = ("SEC-1",),
) -> IssueText:
    return write_issue(change, labels, document, places, code)


def test_it_says_what_changed_and_where() -> None:
    text = write(places=(AffectedPlace("app/session.py", 3, 9), AffectedPlace("a b/ü.md", 1, 1)))
    assert text.title == "Requirement changed: SEC-1 (Login)"
    assert (
        text.body
        == f"""\
A requirement changed, and a person decided that the places below need work.

Document: `Security rules`, `SEC-1`

### Before

```text
Sessions shall end after 60 minutes.
```

### Now

```text
Sessions shall end after 15 minutes.
```

### Places that need work

- [ ] `app/session.py`, [lines 3 to 9](https://github.com/acme/shop/blob/{COMMIT}/app/session.py?plain=1#L3-L9)
- [ ] `a b/ü.md`, [line 1](https://github.com/acme/shop/blob/{COMMIT}/a%20b/%C3%BC.md?plain=1#L1-L1)

Lines are from commit aaaaaaaaaa. Other places can be affected too."""
    )


def test_the_title_has_the_newest_names() -> None:
    moved = Change(CHANGE.old, CHANGE.new, ("Access", "Sessions"))
    text = write(moved, labels=("SEC-31", "SEC-17"))
    assert text.title == "Requirement changed: SEC-31 (Sessions)"
    assert "`SEC-31, SEC-17`" in text.body


def test_added_and_removed_requirements_have_one_version() -> None:
    added = write(Change((), CHANGE.new, ()), labels=())
    assert added.title == "New requirement: Security rules"
    assert "### Before" not in added.body
    removed = write(Change(CHANGE.old, (), ("Login",)), code=Code(COMMIT, None))
    assert removed.title == "Requirement removed: SEC-1 (Login)"
    assert "### Now" not in removed.body
    assert "- [ ] `app/session.py`, lines 3 to 9\n" in removed.body


@pytest.mark.parametrize(
    "hostile",
    [
        "```\n@everyone fixes #1 ![x](https://evil.example/x.png)",
        "`````` <!-- --> <img src=x>",
        "~~~\n</code></pre>",
    ],
)
def test_the_words_of_a_document_stay_in_their_block(hostile: str) -> None:
    body = write(Change((hostile,), (), ())).body
    opening = next(line for line in body.splitlines() if line.endswith("`text"))
    fence = opening.removesuffix("text")
    assert body.count(f"\n{fence}\n") == 1  # Only its own end closes it.
    inside = body.partition(f"{opening}\n")[2].partition(f"\n{fence}\n")[0]
    assert inside == hostile
    assert fence not in inside


def test_names_cannot_leave_their_place() -> None:
    place = AffectedPlace("a`b](https://evil.example) @me\n# x.py", 1, 2)
    text = write(document="x`` @team\n- [ ] y", places=(place,), labels=("SEC\n@a",))
    lines = text.body.splitlines()
    assert "Document: ``` x`` @team - [ ] y ```, `SEC @a`" in lines
    [listed] = [line for line in lines if line.startswith("- [ ]")]
    assert listed.startswith("- [ ] `` a`b](https://evil.example) @me # x.py ``, [lines 1 to 2](")
    assert "/a%60b%5D%28https%3A//evil.example%29%20%40me%0A%23%20x.py?plain=1#L1-L2)" in listed
    assert "\n" not in text.title


def test_hidden_characters_are_shown() -> None:
    text = write(Change(("60\u202e min\x00\r\nend\tx",), (), ()), document="a\u2066b")
    assert "60[U+202E] min[U+0000]\nend\tx" in text.body
    assert "`a[U+2066]b`" in text.body


def test_long_texts_say_that_they_are_shortened() -> None:
    long = Change(("x" * 50_000,), ("y" * 50_000,), ("z" * 500,))
    many = tuple(AffectedPlace(f"{'d' * 200}/{i}.py", 1, 2) for i in range(130))
    short = tuple(AffectedPlace(f"{i}.py", 1, 2) for i in range(130))
    text = write(long, places=many)
    assert len(text.title) == MAX_TITLE
    assert text.title.endswith("…")
    assert "x…\n```" in text.body
    assert "30 more places are only listed in SpecDiff." in write(places=short).body
    # Every place is listed or counted.
    [more] = re.findall(r"^(\d+) more places are only listed in SpecDiff", text.body, re.M)
    assert text.body.count("- [ ] ") + int(more) == 130
    assert len(text.body) <= MAX_BODY
