"""Measure how well SpecDiff finds the stored document that a new file replaces.

Every upload is tried twice: with all stored documents, and without the one it replaces. The second
time, "nothing" is the right answer.

Usage: uv run --project backend python evals/run_library.py dev|heldout|heldout-2 [--details]
"""

import json
import re
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import PurePath

from run_alignment import EVALS, ROOT, git

from specdiff.compare.documents import read_passages
from specdiff.compare.recognition import (
    RECOGNIZER_VERSION,
    Decision,
    Sheet,
    read_sheet,
    recognize,
)
from specdiff.ingest.formats import SourceFormat
from specdiff.ingest.requirements import parse_requirements

SPLITS = ("dev", "heldout", "heldout-2")
_HEAD = re.compile(r"^=== (stored|upload) (.+?)(?: replaces (.+))?\n", re.MULTILINE)


@dataclass(frozen=True)
class File:
    name: str
    text: str
    sheet: Sheet


@dataclass(frozen=True)
class Case:
    upload: File
    stored: tuple[File, ...]
    wanted: str | None


Answer = tuple[Decision, list[str]]  # The names are candidates, best first.


def make_file(name: str, text: str) -> File:
    source_format: SourceFormat = "text" if name.endswith(".txt") else "markdown"
    data = text.encode()
    passages = read_passages(parse_requirements(data, source_format), data, source_format)
    return File(name, text, read_sheet(passages, name))


def load_cases(split: str) -> list[Case]:
    text = (EVALS / "library" / f"{split}.txt").read_text(encoding="utf-8")
    heads = list(_HEAD.finditer(text))
    ends = [*(head.start() for head in heads[1:]), len(text)]
    stored, uploads = [], []
    for head, end in zip(heads, ends, strict=True):
        file = make_file(head[2], text[head.end() : end])
        if head[1] == "stored":
            stored.append(file)
        else:
            uploads.append((file, None if head[3] == "nothing" else head[3]))
    cases = []
    for file, wanted in uploads:
        if wanted is not None and wanted not in {item.name for item in stored}:
            raise ValueError(f"{file.name} replaces the unknown document {wanted}")
        cases.append(Case(file, tuple(stored), wanted))
        if wanted is not None:
            others = tuple(item for item in stored if item.name != wanted)
            cases.append(Case(file, others, None))
    return cases


def by_file_name(upload: File, stored: Sequence[File]) -> Answer:
    """Simplest baseline: a file replaces the one with the same name, without its version."""

    def plain(name: str) -> str:
        return re.sub(r"[\W_]*(v?\d+|new|draft|final|copy)*[\W_]*$", "", PurePath(name).stem)

    names = [item.name for item in stored if plain(item.name) == plain(upload.name)]
    return ("match", names) if names else ("new", [])


def by_title(upload: File, stored: Sequence[File]) -> Answer:
    names = [item.name for item in stored if item.sheet.title == upload.sheet.title]
    return ("match", names) if names else ("new", [])


def by_recognition(upload: File, stored: Sequence[File]) -> Answer:
    found = recognize(upload.sheet, [item.sheet for item in stored])
    return found.decision, [stored[item.place].name for item in found.candidates]


SYSTEMS: dict[str, Callable[[File, Sequence[File]], Answer]] = {
    "same file name": by_file_name,
    "same title": by_title,
    "recognition": by_recognition,
}


def measure(
    cases: Sequence[Case], system: Callable[[File, Sequence[File]], Answer]
) -> dict[str, object]:
    replaced = [case for case in cases if case.wanted is not None]
    counts = dict.fromkeys(("right", "wrong", "asked", "listed first", "missed", "new right"), 0)
    details = []
    for case in cases:
        decision, names = system(case.upload, case.stored)
        first = names[0] if names else None
        if decision == "match":
            outcome = "right" if first == case.wanted else "wrong"
        elif decision == "unsure":
            outcome = "asked"
            counts["listed first"] += case.wanted is not None and first == case.wanted
        else:
            outcome = "missed" if case.wanted is not None else "new right"
        counts[outcome] += 1
        details.append(
            [case.upload.name, len(case.stored), case.wanted, decision, names[:3], outcome]
        )
    asked_replaced = sum(1 for item in details if item[5] == "asked" and item[2] is not None)
    return {
        "suggested the right document": f"{counts['right']} of {len(replaced)}",
        "suggested a wrong document": f"{counts['wrong']} of {len(cases)}",
        "missed the document": f"{counts['missed']} of {len(replaced)}",
        "asked, with the right one first": f"{counts['listed first']} of {asked_replaced}",
        "called new correctly": f"{counts['new right']} of {len(cases) - len(replaced)}",
        "asked although new": f"{counts['asked'] - asked_replaced} of {len(cases) - len(replaced)}",
        "details": details,
    }


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in SPLITS:
        print(__doc__)
        return 2
    split = sys.argv[1]
    cases = load_cases(split)
    started = time.perf_counter()
    results = {title: measure(cases, system) for title, system in SYSTEMS.items()}
    data = (EVALS / "library" / f"{split}.txt").read_bytes().replace(b"\r\n", b"\n")
    record = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "split": split,
        "recognizer_version": RECOGNIZER_VERSION,
        "revision": git("rev-parse", "HEAD"),
        "uncommitted_changes": bool(git("status", "--porcelain")),
        "seconds": round(time.perf_counter() - started, 3),
        "sha256": sha256(data).hexdigest(),
        "results": results,
    }
    runs = EVALS / "runs"
    runs.mkdir(exist_ok=True)
    path = runs / f"library-{split}-{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"{split}: {len(cases)} cases")
    for title, result in results.items():
        print(f"\n{title}")
        for key, value in result.items():
            if key != "details":
                print(f"  {key}: {value}")
    if "--details" in sys.argv:
        for item in results["recognition"]["details"]:  # type: ignore[attr-defined]
            print(item)
    print(f"\nFull results: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
