"""Write the first text of an issue about a change. A person can edit it before it is sent.

No model writes any of it. The words of a document and the names of files come from people who may
want to do harm, so they stand in code, where GitHub does not turn them into links, pictures or
messages to someone.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import quote

from specdiff.compare.impact import Change

MAX_TITLE = 200  # Characters. GitHub allows 256.
MAX_BODY = 60_000  # GitHub allows 65,536, and SpecDiff adds a few lines.
_MAX_QUOTE = 8_000  # Of each version.
_MAX_PLACES = 100
_MAX_LIST = 40_000  # Characters. Paths can be long.
# Everything that is not shown, or that shows the text in another order. Tabs and new lines stay.
_HIDDEN = re.compile("[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f-\\x9f\\u202a-\\u202e\\u2066-\\u2069]")


@dataclass(frozen=True, slots=True)
class AffectedPlace:
    path: str
    line_start: int
    line_end: int


@dataclass(frozen=True, slots=True)
class Code:
    """Where the places are."""

    commit_sha: str
    address: str | None  # Of the repository on GitHub. None if it is only on this computer.


@dataclass(frozen=True, slots=True)
class IssueText:
    title: str
    body: str


def write_issue(
    change: Change,
    labels: Sequence[str],
    document: str,
    places: Sequence[AffectedPlace],
    code: Code,
) -> IssueText:
    """`labels` are what the document calls the requirement, the newest first."""
    what = "Requirement changed"
    if not change.old or not change.new:
        what = "New requirement" if change.new else "Requirement removed"
    # Both have several names if the requirement moved. The newest says best where it is now.
    label, subject = labels[0] if labels else "", next(filter(None, reversed(change.subjects)), "")
    name = f"{label} ({subject})" if label and subject else label or subject or document
    listed: list[str] = []
    for line in (_place(place, code) for place in places[:_MAX_PLACES]):
        if sum(map(len, listed)) + len(line) > _MAX_LIST:
            break
        listed.append(line)
    parts = [
        "A requirement changed, and a person decided that the places below need work.",
        f"Document: {_code(document)}" + (f", {_code(', '.join(labels))}" if labels else ""),
        *_version("Before", change.old),
        *_version("Now", change.new),
        "### Places that need work",
        "\n".join(listed),
    ]
    if (more := len(places) - len(listed)) > 0:
        parts.append(f"{more} more places are only listed in SpecDiff.")
    parts.append(f"Lines are from commit {code.commit_sha[:10]}. Other places can be affected too.")
    return IssueText(_shorten(f"{what}: {_one_line(name)}", MAX_TITLE), "\n\n".join(parts))


def _version(title: str, texts: Sequence[str]) -> list[str]:
    if not texts:
        return []
    text = _shorten(_reveal("\n\n".join(texts)), _MAX_QUOTE)
    # Longer than every row of backticks inside, so that the text cannot end the block.
    fence = "`" * max(3, _longest_backticks(text) + 1)
    return [f"### {title}", f"{fence}text\n{text}\n{fence}"]


def _place(place: AffectedPlace, code: Code) -> str:
    lines = f"line {place.line_start}"
    if place.line_end > place.line_start:
        lines = f"lines {place.line_start} to {place.line_end}"
    if code.address is None:
        return f"- [ ] {_code(place.path)}, {lines}"
    # Without `plain`, GitHub shows Markdown as a page, where lines have no numbers.
    path = f"{quote(code.commit_sha)}/{quote(place.path)}?plain=1"
    address = f"{code.address}/blob/{path}#L{place.line_start}-L{place.line_end}"
    return f"- [ ] {_code(place.path)}, [{lines}]({address})"


def _code(text: str) -> str:
    text = _one_line(text)
    fence = "`" * (_longest_backticks(text) + 1)
    space = " " if "`" in text else ""
    return f"{fence}{space}{text}{space}{fence}"


def _longest_backticks(text: str) -> int:
    return max((len(x) for x in re.findall("`+", text)), default=0)


def _one_line(text: str) -> str:
    return " ".join(_reveal(text).split())


def _reveal(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return _HIDDEN.sub(lambda found: f"[U+{ord(found[0]):04X}]", text)


def _shorten(text: str, most: int) -> str:
    return text if len(text) <= most else text[: most - 1].rstrip() + "…"
