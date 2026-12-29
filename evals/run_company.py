"""Measure SpecDiff on whole synthetic company documents: Word files in, the rows on the screen out.

Usage: uv run --project backend python evals/run_company.py dev|heldout [--details]

`company_documents.py` explains the answers. Never look at the details of `heldout` before a next
version is measured on it. Never calls a model.
"""

import json
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from difflib import SequenceMatcher
from hashlib import sha256
from typing import Literal

from company_documents import FOLDER, Document, Item, Link, file_name, load_documents
from run_alignment import EVALS, ROOT, git

from specdiff.compare.changes import CHANGE_RULES_VERSION
from specdiff.compare.documents import Passage, compare_documents, read_passages
from specdiff.compare.recognition import read_sheet, recognize
from specdiff.ingest.requirements import parse_requirements

FILES = ROOT / "examples" / "company"
SPLITS = ("dev", "heldout")

# What a reader sees at one passage: nothing to read, a question, or a change of meaning.
Shown = Literal["quiet", "asks", "change"]
SHOWN: dict[str, Shown] = {
    "same": "quiet",
    "details": "quiet",
    "version": "quiet",
    "reworded": "quiet",
    "unclear": "asks",
    "uncertain": "asks",
    "split": "asks",
    "merge": "asks",
    "material": "change",
    "added": "change",
    "removed": "change",
}
_NUMBER = re.compile(r"^\d+(?:\.\d+)*\.?\s+")


@dataclass(frozen=True)
class Case:
    document: Document
    old: tuple[Passage, ...]
    new: tuple[Passage, ...]
    # Where each passage of the answer is among the passages that SpecDiff read.
    old_places: dict[int, int]
    new_places: dict[int, int]
    front: tuple[int, int]  # How many passages the first page has.


def read_file(document: Document, version: int) -> tuple[Passage, ...]:
    data = (FILES / file_name(document, version)).read_bytes()
    return read_passages(parse_requirements(data, "word"), data, "word")


def find_places(items: Sequence[Item], passages: Sequence[Passage]) -> dict[int, int]:
    """Both are in reading order. Fail if anything after the first page is lost or unknown."""
    texts = [
        # The first cell of a row can be read as its label, such as "P1".
        {_NUMBER.sub("", x.item.text), f"{x.item.label} {x.item.text}"}
        for x in passages
    ]
    start = next(place for place, text in enumerate(texts) if items[0].plain in text)
    for text, item in zip(texts[start:], items, strict=True):
        if item.plain not in text:
            raise ValueError(f"The Word file and its source differ: {text}, {item.plain!r}")
    return {place: start + place for place in range(len(items))}


def load_cases(split: str) -> list[Case]:
    cases = []
    for document in load_documents(split):
        old, new = read_file(document, 1), read_file(document, 2)
        places = find_places(document.old, old), find_places(document.new, new)
        cases.append(Case(document, old, new, *places, (places[0][0], places[1][0])))
    return cases


Rows = list[tuple[tuple[int, ...], tuple[int, ...], str]]  # Places on both sides, and the outcome.


def by_text(case: Case) -> Rows:
    """Like comparing two files: a passage whose text is not the same in the same order changed."""
    # With the typed number of a clause, which SpecDiff reads as its label.
    old, new = (
        [f"{passage.item.label} {passage.item.source_text}" for passage in side]
        for side in (case.old, case.new)
    )
    rows: Rows = []
    for kind, a, b, c, d in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if kind == "equal":
            rows += [((x,), (y,), "same") for x, y in zip(range(a, b), range(c, d), strict=True)]
        elif kind == "replace" and b - a == d - c:
            pairs = zip(range(a, b), range(c, d), strict=True)
            rows += [((x,), (y,), "material") for x, y in pairs]
        else:
            rows += [((x,), (), "removed") for x in range(a, b)]
            rows += [((), (y,), "added") for y in range(c, d)]
    return rows


def by_specdiff(case: Case) -> Rows:
    rows: Rows = []
    seen: tuple[set[int], set[int]] = set(), set()
    for row in compare_documents(case.old, case.new).rows:
        rows.append((row.group.old, row.group.new, row.outcome))
        seen[0].update(row.group.old)
        seen[1].update(row.group.new)
    # Headings that did not change are not in a row.
    left = [
        [x for x in range(len(side)) if x not in seen[n]]
        for n, side in enumerate((case.old, case.new))
    ]
    return rows + [((x,), (y,), "same") for x, y in zip(*left, strict=True)]


SYSTEMS: dict[str, Callable[[Case], Rows]] = {"text comparison": by_text, "SpecDiff": by_specdiff}


def judge(case: Case, link: Link, rows: Rows) -> tuple[Shown, bool, list[str]]:
    """What a reader sees at this passage, and whether both sides are in one row."""
    old = {case.old_places[x] for x in link.old}
    new = {case.new_places[y] for y in link.new}
    here = [row for row in rows if old & set(row[0]) or new & set(row[1])]
    shown = [SHOWN[row[2]] for row in here]
    together = len(here) == 1 and set(here[0][0]) == old and set(here[0][1]) == new
    loudest: Shown = "change" if "change" in shown else "asks" if "asks" in shown else "quiet"
    return loudest, together, [row[2] for row in here]


def measure(cases: Sequence[Case], system: Callable[[Case], Rows]) -> dict[str, object]:
    counts: Counter[tuple[str, str]] = Counter()
    apart = front = 0
    mistakes = []
    for case in cases:
        rows = system(case)
        front += sum(
            SHOWN[outcome] != "quiet"
            and all(x < case.front[0] for x in old)
            and all(y < case.front[1] for y in new)
            for old, new, outcome in rows
        )
        for link in case.document.links:
            shown, together, outcomes = judge(case, link, rows)
            group = {"added": "real", "removed": "real", "material": "real"}.get(
                link.effect, link.effect
            )
            counts[group, shown] += 1
            apart += link.effect in ("material", "harmless") and not together
            if shown != ("change" if group == "real" else "quiet") or not together:
                mistakes.append(
                    {
                        "document": case.document.name,
                        "wanted": link.effect,
                        "found": outcomes,
                        "old": [case.document.old[x].plain for x in link.old],
                        "new": [case.document.new[y].plain for y in link.new],
                    }
                )
    raised = {
        group: sum(n for (name, shown), n in counts.items() if name == group and shown != "quiet")
        for group in ("real", "harmless", "same")
    }
    real, harmless, same = (
        sum(n for (group, _), n in counts.items() if group == name)
        for name in ("real", "harmless", "same")
    )
    return {
        "real changes shown as changes": f"{counts['real', 'change']} of {real}",
        "real changes left as a question": counts["real", "asks"],
        "real changes hidden": counts["real", "quiet"],
        "harmless edits kept quiet": f"{counts['harmless', 'quiet']} of {harmless}",
        "harmless edits left as a question": counts["harmless", "asks"],
        "harmless edits called changes": counts["harmless", "change"],
        "unchanged passages raised": f"{same - counts['same', 'quiet']} of {same}",
        "changed passages not matched exactly": apart,
        "really changed among all that was raised": f"{raised['real']} of {sum(raised.values())}",
        "rows raised on the first page": front,
        "mistakes": mistakes,
    }


def recognized(cases: Sequence[Case]) -> str:
    """Whether each new file is offered as the next version of the right document."""
    sheets = [read_sheet(case.old, file_name(case.document, 1)) for case in cases]
    right = 0
    for place, case in enumerate(cases):
        found = recognize(read_sheet(case.new, file_name(case.document, 2)), sheets)
        right += found.decision == "match" and found.candidates[0].place == place
    return f"{right} of {len(cases)}"


def digests(split: str) -> dict[str, str]:
    sources = sorted((FOLDER / split).glob("*.txt"))
    files = [
        FILES / file_name(document, version)
        for document in load_documents(split)
        for version in (1, 2)
    ]
    return {
        **{x.name: sha256(x.read_bytes().replace(b"\r\n", b"\n")).hexdigest() for x in sources},
        **{x.name: sha256(x.read_bytes()).hexdigest() for x in files},
    }


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in SPLITS:
        print(__doc__)
        return 2
    split = sys.argv[1]
    cases = load_cases(split)
    started = time.perf_counter()
    results = {title: measure(cases, system) for title, system in SYSTEMS.items()}
    record = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "split": split,
        "rules_version": CHANGE_RULES_VERSION,
        "revision": git("rev-parse", "HEAD"),
        "uncommitted_changes": bool(git("status", "--porcelain")),
        "seconds": round(time.perf_counter() - started, 3),
        "sha256": digests(split),
        "results": results,
        "new files recognized": recognized(cases),
    }
    runs = EVALS / "runs"
    runs.mkdir(exist_ok=True)
    path = runs / f"company-{split}-{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"{split}: {len(cases)} documents, {sum(len(x.document.links) for x in cases)} passages")
    for title, result in results.items():
        print(f"\n{title}")
        for key, value in result.items():
            if key != "mistakes":
                print(f"  {key}: {value}")
    print(f"\nnew files recognized: {record['new files recognized']}")
    if "--details" in sys.argv:
        print(json.dumps(results["SpecDiff"]["mistakes"], indent=1, ensure_ascii=False))
    print(f"Full results: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
