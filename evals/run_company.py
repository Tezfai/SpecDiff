"""Measure SpecDiff on whole synthetic company documents: Word files in, the rows on the screen out.

Usage: uv run --project backend python evals/run_company.py dev|heldout|heldout-2 [--details]
       [--model gpt-6-luna --max-total-usd 1 [--fresh]]

`company_documents.py` explains the answers. Never look at the details of `heldout` or `heldout-2`
before a next version is measured on them.

Without a model, this says what asking about the open questions would cost at most. With --model it
COSTS MONEY and needs SPECDIFF_OPENAI_API_KEY. The limit covers all runs ever recorded in
evals/runs/model-calls.jsonl. An answer in that file is used again for free, unless --fresh asks
again to see how much answers vary.
"""

import argparse
import json
import re
import time
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from difflib import SequenceMatcher
from hashlib import sha256
from typing import Any, Literal

from company_documents import FOLDER, SPLITS, Document, Item, Link, file_name, load_documents
from run_alignment import EVALS, ROOT, git
from run_model import Asker

from specdiff.compare.changes import CHANGE_RULES_VERSION, assess_change
from specdiff.compare.documents import Passage, compare_documents, read_passages
from specdiff.compare.judgement import (
    PROMPT_VERSION,
    SCHEMA_VERSION,
    Judgement,
    build_request,
    can_judge,
    check_answer,
)
from specdiff.compare.recognition import read_sheet, recognize
from specdiff.config import Settings
from specdiff.ingest.requirements import Requirement, parse_requirements
from specdiff.models.openai import OpenAIProvider
from specdiff.models.provider import ModelRequest

FILES = ROOT / "examples" / "company"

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
NUMBER = re.compile(r"^\d+(?:\.\d+)*\.?\s+")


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
        {NUMBER.sub("", x.item.text), f"{x.item.label} {x.item.text}"}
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


@dataclass(frozen=True)
class Question:
    """A passage that the rules left open."""

    group: str  # What the answer says: real or harmless.
    # None if a model cannot be asked, for example because one clause became two.
    sides: tuple[Requirement, Requirement] | None
    in_app: bool  # Whether the screen offers to ask.

    def request(self) -> ModelRequest | None:
        return self.sides and build_request(*self.sides, assess_change(*self.sides))


def open_questions(cases: Sequence[Case]) -> list[Question]:
    questions = []
    for case in cases:
        shown = by_specdiff(case)
        compared = compare_documents(case.old, case.new).rows
        for link in case.document.links:
            if judge(case, link, shown)[0] != "asks":
                continue
            old = {case.old_places[x] for x in link.old}
            new = {case.new_places[y] for y in link.new}
            here = [x for x in compared if old & set(x.group.old) or new & set(x.group.new)]
            sides = None
            if len(here) == 1 and (found := here[0].assessment):
                texts = case.old[here[0].group.old[0]].item, case.new[here[0].group.new[0]].item
                sides = texts if can_judge(*texts, found) else None
            group = link.effect if link.effect in ("same", "harmless") else "real"
            questions.append(Question(group, sides, any(x.can_ask for x in here)))
    return questions


def ask_model(
    questions: Sequence[Question], ask: Callable[..., tuple[Judgement | None, list[Any]]]
) -> tuple[dict[str, dict[str, int]], list[Any]]:
    """What the model said about the open questions, and its calls."""

    def answer(question: Question) -> tuple[str, list[Any]]:
        sides, request = question.sides, question.request()
        if sides is None or request is None:
            return "not asked", []
        found, calls = ask(request, lambda text: check_answer(text, *sides))
        return found.verdict if found else "no usable answer", calls

    with ThreadPoolExecutor(6) as pool:
        answers = list(pool.map(answer, questions))
    table: dict[str, dict[str, int]] = {}
    for question, (said, _) in zip(questions, answers, strict=True):
        place = "offered by the screen" if question.in_app else "not offered by the screen"
        row = table.setdefault(f"{question.group}, {place}", {})
        row[said] = row.get(said, 0) + 1
    return table, [call for _, calls in answers for call in calls]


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


def read_options() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="See the first lines of this file.")
    parser.add_argument("split", choices=SPLITS)
    parser.add_argument("--details", action="store_true")
    parser.add_argument("--model", help="costs money")
    parser.add_argument("--max-total-usd", type=Decimal)
    parser.add_argument("--fresh", action="store_true")
    options = parser.parse_args()
    if options.model and options.max_total_usd is None:
        parser.error("--model needs --max-total-usd")
    return options


def main() -> int:
    options = read_options()
    split = options.split
    settings = Settings()
    if options.model and settings.openai_api_key is None:
        print("Set SPECDIFF_OPENAI_API_KEY first.")
        return 2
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
    questions = open_questions(cases)
    requests = [request for x in questions if (request := x.request())]
    asked = f"{len(questions)} open questions, {len(requests)} that a model can judge, "
    asked += f"{sum(x.in_app for x in questions)} of them offered by the screen"
    if options.model and settings.openai_api_key:
        provider = OpenAIProvider(settings.openai_api_key, options.model, settings.openai_effort)
        asker = Asker(provider, options.max_total_usd, reuse=not options.fresh)
        table, calls = ask_model(questions, asker.ask)
        seconds = sorted(call["seconds"] for call in calls)
        record["model"] = {
            "model": options.model,
            "effort": settings.openai_effort,
            "reported models": sorted({str(call.get("reported_model")) for call in calls}),
            "versions": [CHANGE_RULES_VERSION, PROMPT_VERSION, SCHEMA_VERSION],
            "open questions": len(questions),
            "answers": table,
            "calls": len(calls),
            "invalid answers": dict(Counter(x["invalid"] for x in calls if "invalid" in x)),
            "dollars": str(sum((Decimal(call["cost"]) for call in calls), Decimal(0))),
            "seconds (median, longest)": [seconds[len(seconds) // 2], seconds[-1]],
            "spent in all runs": str(asker.spent),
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
    print(f"\n{asked}")
    if options.model:
        print(json.dumps(record["model"], indent=1))
    elif settings.openai_api_key:
        planned = OpenAIProvider(settings.openai_api_key, settings.openai_model)
        most = sum((planned.highest_cost(x) for x in requests), Decimal(0))
        print(f"Asking {settings.openai_model} would cost at most ${most}.")
    if options.details:
        print(json.dumps(results["SpecDiff"]["mistakes"], indent=1, ensure_ascii=False))
    print(f"Full results: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
