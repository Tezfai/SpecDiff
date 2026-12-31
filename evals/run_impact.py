"""Measure whether a model can tell which suggested files a changed requirement really affects.

The first 10 results of text search are checked one by one, as a person would do with "Ask AI", on
the labeled projects of evals/retrieval among the source code of some installed libraries. A result
is affected if it holds a labeled line. PostgreSQL must be running.

Without a model, this measures the two simpler methods and says what asking would cost at most.
With one it COSTS MONEY and sends those results to OpenAI. All of these texts are synthetic or
public. Answers are kept in evals/runs/model-calls.jsonl, so equal questions are paid for once.

Usage: uv run --project backend python evals/run_impact.py
       dev|heldout|heldout-2|heldout-3|ledgerlite [--model gpt-6-luna --max-total-usd 1] [--details]

The limit covers all runs ever recorded in that file, not only this one. Never use --details on a
held-out set.
"""

import argparse
import importlib.metadata
import json
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Any

from run_alignment import EVALS, ROOT, git
from run_model import Asker
from run_retrieval import LIBRARIES, SPLITS, Case, holds, list_sources, open_cases

from specdiff.compare.clues import CLUES_VERSION, Clue, find_clues, names_of
from specdiff.compare.impact import (
    PROMPT_VERSION,
    SCHEMA_VERSION,
    Change,
    Finding,
    Piece,
    build_request,
    check_answer,
)
from specdiff.config import Settings
from specdiff.models.openai import OpenAIProvider
from specdiff.storage.search import SEARCH_VERSION, Found, search_snapshot

CHECKED = 10  # As many as the screen shows at first.


@dataclass(frozen=True)
class Suggestion:
    case: Case
    change: Change
    clues: tuple[Clue, ...]
    found: Found

    @property
    def piece(self) -> Piece:
        return Piece(self.found.path, self.found.line_start, self.found.text)

    @property
    def is_affected(self) -> bool:
        place = (self.found.path, self.found.line_start, self.found.line_end)
        return any(holds(place, line) for line in self.case.affected)


# True: it needs work. False: it does not. None: a person must decide.
Opinion = bool | None


def list_suggestions(cases: Sequence[Case]) -> list[Suggestion]:
    suggestions = []
    for case in cases:
        change = Change(
            (case.old,) if case.old else (), (case.new,) if case.new else (), subjects=()
        )
        clues = find_clues(change.old, change.new)
        project = case.project
        results = search_snapshot(
            project.connection,
            project.tenant_id,
            project.snapshot_id,
            clues,
            is_new=not change.old,
            limit=CHECKED,
        )
        suggestions += [Suggestion(case, change, clues, item) for item in results]
    return suggestions


def by_trusting_the_search(item: Suggestion) -> Opinion:
    """What SpecDiff does without a model: everything that it lists may be affected."""
    return True


def by_the_earlier_amount(item: Suggestion) -> Opinion:
    """Simplest rule: keep what has the amount that changed. Without one, keep everything."""
    amounts = {names_of([clue])[0] for clue in item.clues if clue.kind == "amount"}
    return not amounts or not amounts.isdisjoint(item.found.in_text)


def measure(items: Sequence[Suggestion], opinions: Sequence[Opinion]) -> dict[str, object]:
    judged = list(zip(items, opinions, strict=True))
    affected = sum(item.is_affected for item in items)
    kept = [item for item, opinion in judged if opinion]
    right = sum(item.is_affected for item in kept)
    needless = {item.case.id for item in items if not item.case.affected}
    return {
        "results that it calls affected": f"{len(kept)} of {len(items)}",
        "of these, really affected (precision)": f"{right} of {len(kept)}",
        "affected results that it keeps (recall)": f"{right} of {affected}",
        "affected results that it wrongly calls unaffected": sum(
            item.is_affected for item, opinion in judged if opinion is False
        ),
        "left to a person": sum(opinion is None for opinion in opinions),
        "changes that affect nothing, but something is called affected": (
            f"{len({item.case.id for item in kept} & needless)} of {len(needless)}"
        ),
    }


def opinion_of(finding: Finding | None) -> Opinion:
    if finding is None or finding.impact == "uncertain":
        return None
    return finding.impact != "none"


def describe_evidence(items: Sequence[Suggestion], findings: Sequence[Finding | None]) -> str:
    """How often a right answer points at a line that a label names too."""
    right = [
        (item, finding)
        for item, finding in zip(items, findings, strict=True)
        if finding and finding.evidence and item.is_affected
    ]
    exact = sum(
        any((item.found.path, x.line) in item.case.affected for x in finding.evidence)
        for item, finding in right
    )
    return f"{exact} of {len(right)}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure the check of single suggestions.")
    parser.add_argument("split", choices=SPLITS)
    parser.add_argument("--model", help="costs money")
    parser.add_argument("--max-total-usd", type=Decimal, default=Decimal(0))
    parser.add_argument("--details", action="store_true", help="never use it on a held-out set")
    options = parser.parse_args()
    settings = Settings()
    if options.model and settings.openai_api_key is None:
        print("Set SPECDIFF_OPENAI_API_KEY first.")
        return 2

    with open_cases(options.split) as cases:
        items = list_suggestions(cases)
    requests = [build_request(item.change, item.piece) for item in items]
    systems: dict[str, Callable[[Suggestion], Opinion]] = {
        "everything that the search lists": by_trusting_the_search,
        "only results with the earlier amount": by_the_earlier_amount,
    }
    results = {
        title: measure(items, [system(item) for item in items]) for title, system in systems.items()
    }
    record: dict[str, Any] = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "split": options.split,
        "versions": [CLUES_VERSION, SEARCH_VERSION, PROMPT_VERSION, SCHEMA_VERSION],
        "revision": git("rev-parse", "HEAD"),
        "uncommitted_changes": bool(git("status", "--porcelain")),
        "libraries": {name: importlib.metadata.version(name) for name in LIBRARIES},
        "sha256": {
            path.name: sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for path in list_sources(options.split)
        },
        "changes": len(cases),
        "results checked": len(items),
        "really affected": sum(item.is_affected for item in items),
    }
    runs = EVALS / "runs"
    runs.mkdir(exist_ok=True)
    if options.model and settings.openai_api_key:
        provider = OpenAIProvider(settings.openai_api_key, options.model, settings.openai_effort)
        asker = Asker(provider, options.max_total_usd, reuse=True)
        before = asker.spent

        def ask(number: int) -> tuple[Finding | None, list[dict[str, Any]]]:
            return asker.ask(requests[number], lambda x: check_answer(x, items[number].piece))

        with ThreadPoolExecutor(6) as pool:
            asked = list(pool.map(ask, range(len(items))))
        findings = [finding for finding, _ in asked]
        calls = [call for _, used in asked for call in used]
        seconds = sorted(call["seconds"] for call in calls)
        results[f"asking {options.model}"] = measure(items, [opinion_of(x) for x in findings])
        record |= {
            "model": options.model,
            "effort": settings.openai_effort,
            "reported models": sorted({str(call.get("reported_model")) for call in calls}),
            "calls": len(calls),
            "outcomes": dict(Counter(call["outcome"] for call in calls)),
            "invalid answers": dict(Counter(x["invalid"] for x in calls if "invalid" in x)),
            "answers": dict(Counter(x.impact if x else "no usable answer" for x in findings)),
            "right answers that point at a labeled line": describe_evidence(items, findings),
            "cost of these calls": str(sum((Decimal(x["cost"]) for x in calls), Decimal(0))),
            "seconds (median, longest)": [seconds[len(seconds) // 2], seconds[-1]],
            "spent in this run": str(asker.spent - before),
            "spent in all runs": str(asker.spent),
        }
        if options.details:
            for item, finding in zip(items, findings, strict=True):
                if opinion_of(finding) is not item.is_affected:
                    print(item.case.id, item.found.path, item.found.line_start, finding)
    elif settings.openai_api_key:
        planned = OpenAIProvider(settings.openai_api_key, settings.openai_model)
        most = sum((planned.highest_cost(request) for request in requests), Decimal(0))
        print(f"Asking {settings.openai_model} would take {len(requests)} calls, at most ${most}.")
    record["results"] = results
    name = f"impact-{options.split}-{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
    (runs / name).write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")

    for key, value in record.items():
        if key not in ("results", "sha256", "libraries"):
            print(f"{key}: {value}")
    for title, result in results.items():
        print(f"\n{title}")
        for key, value in result.items():
            print(f"  {key}: {value}")
    print(f"\nFull results: {(runs / name).relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
