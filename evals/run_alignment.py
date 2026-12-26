"""Measure how well requirements are matched across versions.

Usage: uv run --project backend python evals/run_alignment.py dev|heldout [--details]
"""

import json
import platform
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from specdiff.compare.alignment import ALIGNER_VERSION, align_requirements
from specdiff.compare.wording import pair_equal_text
from specdiff.ingest.requirements import Requirement, parse_requirements

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
LEDGERLITE = ROOT / "examples" / "ledgerlite"

Group = tuple[frozenset[str], frozenset[str]]
Requirements = Sequence[Requirement]


@dataclass(frozen=True)
class Case:
    name: str
    old: tuple[Requirement, ...]
    new: tuple[Requirement, ...]
    groups: frozenset[Group]
    digest: str


@dataclass(frozen=True)
class Prediction:
    groups: frozenset[Group]
    uncertain: int = 0  # Abstentions. They count as missed links.


def name(requirement: Requirement) -> str:
    return requirement.label or f"L{requirement.line_start}"


def links(groups: frozenset[Group]) -> set[tuple[str, str]]:
    return {(old, new) for before, after in groups for old in before for new in after}


def by_label(old: Requirements, new: Requirements) -> Prediction:
    """Simplest baseline: the same label is the same requirement."""
    labels = {item.label for item in old} & {item.label for item in new} - {None}
    return Prediction(frozenset((frozenset([x]), frozenset([x])) for x in labels if x))


def by_wording(old: Requirements, new: Requirements) -> Prediction:
    """The first method: equal text, then a label that is left exactly once on both sides."""
    pairs = pair_equal_text(old, new)
    left_old = [item.label for x, item in enumerate(old) if x not in pairs]
    left_new = [item.label for y, item in enumerate(new) if y not in pairs.values()]
    groups = {(name(old[x]), name(new[y])) for x, y in pairs.items()} | {
        (label, label)
        for label in left_old
        if label and left_old.count(label) == left_new.count(label) == 1
    }
    return Prediction(frozenset((frozenset([x]), frozenset([y])) for x, y in groups))


def by_alignment(old: Requirements, new: Requirements) -> Prediction:
    groups = align_requirements(old, new).groups
    return Prediction(
        frozenset(
            (frozenset(name(old[x]) for x in group.old), frozenset(name(new[x]) for x in group.new))
            for group in groups
            if group.relation in ("same", "split", "merge")
        ),
        sum(group.relation == "uncertain" for group in groups),
    )


SYSTEMS: dict[str, Callable[[Requirements, Requirements], Prediction]] = {
    "same label": by_label,
    "same wording, then label": by_wording,
    "alignment": by_alignment,
}


def load_cases(split: str) -> list[Case]:
    cases = []
    for folder in sorted((EVALS / "alignment" / split).iterdir()):
        key = json.loads((folder / "expected.json").read_text(encoding="utf-8"))
        cases.append(
            make_case(folder.name, [folder / "v1.md", folder / "v2.md"], key["groups"], key)
        )
    if split == "dev":
        key = json.loads((LEDGERLITE / "expected.json").read_text(encoding="utf-8"))
        groups = [[case["v1"], case["v2"]] for case in key["cases"] if case["v1"] and case["v2"]]
        specs = [LEDGERLITE / "specs" / f"security-v{number}.md" for number in (1, 2)]
        cases.append(make_case("ledgerlite", specs, groups, key))
    return cases


def make_case(title: str, paths: list[Path], groups: list[list[list[str]]], key: object) -> Case:
    files = [path.read_bytes().replace(b"\r\n", b"\n") for path in paths]
    old, new = (parse_requirements(data, "markdown").requirements for data in files)
    expected = frozenset((frozenset(before), frozenset(after)) for before, after in groups)
    for side, found in enumerate((old, new)):
        unknown = {x for group in expected for x in group[side]} - {name(item) for item in found}
        if unknown:
            raise ValueError(f"{title}: the answer key names unknown requirements {unknown}")
    digest = sha256(b"\0".join([*files, json.dumps(key, sort_keys=True).encode()])).hexdigest()
    return Case(title, old, new, expected, digest)


def measure(cases: list[Case], system: Callable[..., Prediction]) -> dict[str, object]:
    right = predicted = expected = uncertain = complex_right = complex_total = 0
    details = {}
    for case in cases:
        result = system(case.old, case.new)
        found, wanted = links(result.groups), links(case.groups)
        right += len(found & wanted)
        predicted += len(found)
        expected += len(wanted)
        uncertain += result.uncertain
        many = {group for group in case.groups if len(group[0]) + len(group[1]) > 2}
        complex_right += len(many & result.groups)
        complex_total += len(many)
        details[case.name] = {
            "missed": sorted(wanted - found),
            "wrong": sorted(found - wanted),
            "uncertain": result.uncertain,
        }
    precision, recall = right / predicted if predicted else 0.0, right / expected
    return {
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(2 * right / (predicted + expected), 3),
        "links": f"{right} right, {predicted - right} wrong, {expected - right} missed",
        "splits_and_merges": f"{complex_right} of {complex_total}",
        "uncertain": uncertain,
        "details": details,
    }


def git(*arguments: str) -> str:
    command = ["git", *arguments]
    return subprocess.run(  # noqa: S603 - fixed commands
        command, cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in ("dev", "heldout"):
        print(__doc__)
        return 2
    split = sys.argv[1]
    cases = load_cases(split)
    started = time.perf_counter()
    results = {title: measure(cases, system) for title, system in SYSTEMS.items()}
    record = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "split": split,
        "aligner_version": ALIGNER_VERSION,
        "revision": git("rev-parse", "HEAD"),
        "uncommitted_changes": bool(git("status", "--porcelain")),
        "python": platform.python_version(),
        "seconds": round(time.perf_counter() - started, 3),
        "cases": {case.name: case.digest for case in cases},
        "results": results,
    }
    runs = EVALS / "runs"
    runs.mkdir(exist_ok=True)
    path = runs / f"alignment-{split}-{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"{split}: {len(cases)} documents, {sum(len(links(c.groups)) for c in cases)} links")
    for title, result in results.items():
        shown = {key: value for key, value in result.items() if key != "details"}
        print(f"{title}: {', '.join(f'{key} {value}' for key, value in shown.items())}")
    if "--details" in sys.argv:
        print(json.dumps(results["alignment"]["details"], indent=1, ensure_ascii=False))
    print(f"Full results: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
