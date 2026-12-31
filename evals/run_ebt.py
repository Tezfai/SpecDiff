"""Measure the search on EBT, a public dataset with links that people made.

It holds the requirements, tests and Java code of a system for event-based traceability:
J. Cleland-Huang, C. K. Chang, M. Christensen, "Event-Based Traceability for Managing Evolutionary
Change", IEEE Transactions on Software Engineering 29(9), 2003, doi 10.1109/TSE.2003.1232285.
This uses one fixed version of the copy at huggingface.co/datasets/thearod5/ebt. Its texts are not
part of this repository: `--download` puts them into evals/datasets, which Git ignores.

Every requirement is searched as if it were new. A file is found if any piece of it is listed.
The copy links requirements to tests, and code to tests. "Code through a test" follows both links,
so nobody has said that this code belongs to the requirement. No model is used.

Usage: uv run --project backend python evals/run_ebt.py [--download] [--libraries]
`--libraries` hides the files among the source code of installed libraries.
"""

import argparse
import csv
import importlib.metadata
import json
import random
import statistics
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from hashlib import sha256

import httpx2
from run_alignment import EVALS, ROOT, git
from run_retrieval import LIBRARIES, SYSTEMS, Case, Change, System, open_projects

from specdiff.compare.clues import CLUES_VERSION
from specdiff.ingest.repository import INDEXER_VERSION
from specdiff.storage.search import SEARCH_VERSION

FOLDER = EVALS / "datasets" / "ebt"
REVISION = "caa5f574fa1dacc308db6b74f243652ed69181e0"
SOURCE = f"https://huggingface.co/datasets/thearod5/ebt/resolve/{REVISION}"
SHA256 = {
    "artifacts.csv": "f47ff6a3f80bd6bc2e6967c166d552ee1a125b34d0f47b2c4217ea97364f89a2",
    "traces.csv": "bb6d001d88812322876f0d078a5638ac5127bf278b91d7014a2c3d21537fe21a",
}
TOPS = (5, 10, 20)
LISTED = 20  # Pieces, as many as SpecDiff shows. Several can come from one file.
SAMPLES = 10_000

Links = dict[str, frozenset[str]]  # The files that belong to each requirement.


def download() -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    for name, expected in SHA256.items():
        reply = httpx2.get(f"{SOURCE}/{name}", follow_redirects=True, timeout=60)
        data = reply.raise_for_status().content
        if sha256(data).hexdigest() != expected:
            raise ValueError(f"{name} is not the file that was measured before")
        (FOLDER / name).write_bytes(data)


def read_dataset() -> tuple[dict[str, str], dict[str, str], dict[str, Links]]:
    """The files, the requirements, and the links of both kinds."""
    for name, expected in SHA256.items():
        path = FOLDER / name
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != expected:
            raise SystemExit(f"{path.relative_to(ROOT)} is missing or changed: use --download")
    artifacts = {row["id"]: row for row in _read("artifacts.csv")}
    folders = {"Code": ("code", "java"), "Test": ("tests", "txt")}
    files, paths, requirements = {}, {}, {}
    for key, row in artifacts.items():
        if row["layer"] == "Requirement":
            requirements[key] = row["content"]
        else:
            folder, ending = folders[row["layer"]]
            paths[key] = f"{folder}/{key}.{ending}"
            files[paths[key]] = row["content"]

    tests: defaultdict[str, set[str]] = defaultdict(set)
    code_of: defaultdict[str, set[str]] = defaultdict(set)
    for link in _read("traces.csv"):
        source, target = link["s_id"], link["t_id"]
        match artifacts[source]["layer"], artifacts[target]["layer"]:
            case "Test", "Requirement":
                tests[target].add(source)
            case "Code", "Test":
                code_of[target].add(source)
            case kinds:
                raise ValueError(f"unexpected link: {kinds}")
    code = {key: {x for test in found for x in code_of[test]} for key, found in tests.items()}
    return (
        files,
        requirements,
        {
            "tests": {x: frozenset(paths[y] for y in found) for x, found in tests.items()},
            "code through a test": {
                x: frozenset(paths[y] for y in found) for x, found in code.items() if found
            },
        },
    )


def _read(name: str) -> list[dict[str, str]]:
    with (FOLDER / name).open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def list_files(case: Case, system: System) -> list[str]:
    return list(dict.fromkeys(path for path, _, _ in system(case)[:LISTED]))


def measure(found: Mapping[str, Sequence[str]], links: Links) -> dict[str, object]:
    total = sum(map(len, links.values()))
    hits = {top: {x: len(links[x] & set(found[x][:top])) for x in links} for top in TOPS}
    ranks = {
        key: [rank for rank, path in enumerate(found[key], start=1) if path in wanted]
        for key, wanted in links.items()
    }
    precision = [
        sum(place / rank for place, rank in enumerate(ranks[key], start=1)) / len(wanted)
        for key, wanted in links.items()
    ]
    return {
        **{f"found in the first {top}": sum(hits[top].values()) for top in TOPS},
        "links": total,
        "requirements": len(links),
        "recall@10": round(sum(hits[10].values()) / total, 4),
        "95% interval of recall@10": _interval(hits[10], links),
        "MRR": round(statistics.mean(1 / x[0] if x else 0 for x in ranks.values()), 3),
        "MAP": round(statistics.mean(precision), 3),
        "files listed, on average": round(statistics.mean(len(found[x]) for x in links), 1),
        "ranks": ranks,
    }


def _interval(hits: Mapping[str, int], links: Links) -> list[float]:
    """Draws whole requirements again and again, because links of one requirement go together."""
    chance = random.Random(2003)  # noqa: S311 - not for secrets.
    keys = list(links)
    shares = []
    for _ in range(SAMPLES):
        drawn = chance.choices(keys, k=len(keys))
        shares.append(sum(hits[x] for x in drawn) / sum(len(links[x]) for x in drawn))
    shares.sort()
    return [round(shares[int(SAMPLES * share)], 3) for share in (0.025, 0.975)]


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure the search on the public dataset EBT.")
    parser.add_argument("--download", action="store_true", help="fetch the two files first")
    parser.add_argument("--libraries", action="store_true", help="hide the files among libraries")
    options = parser.parse_args()
    if options.download:
        download()
    files, requirements, links = read_dataset()
    changes: list[Change] = [(key, None, text, ()) for key, text in requirements.items()]
    with open_projects([("ebt", files, changes)], alone=not options.libraries) as cases:
        pieces = len(cases[0].project.pieces)
        found = {
            title: {case.id: list_files(case, system) for case in cases}
            for title, system in SYSTEMS.items()
        }
    results = {
        kind: {title: measure(lists, wanted) for title, lists in found.items()}
        for kind, wanted in links.items()
    }
    used = LIBRARIES if options.libraries else ()
    record = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "source": SOURCE,
        "sha256": SHA256,
        "versions": [INDEXER_VERSION, CLUES_VERSION, SEARCH_VERSION],
        "revision": git("rev-parse", "HEAD"),
        "uncommitted_changes": bool(git("status", "--porcelain")),
        "libraries": {name: importlib.metadata.version(name) for name in used},
        "files": len(files),
        "pieces": pieces,
        "requirements": len(requirements),
        "results": results,
    }
    path = EVALS / "runs" / f"ebt-{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")

    print(f"{len(requirements)} requirements, {len(files)} files, {pieces} pieces to search")
    for kind, by_system in results.items():
        for title, result in by_system.items():
            print(f"\n{kind}: {title}")
            for key, value in result.items():
                if key != "ranks":
                    print(f"  {key}: {value}")
    print(f"\nFull results: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
