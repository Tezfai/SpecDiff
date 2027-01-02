"""Write the measured results that SpecDiff shows on its metrics screen.

Everything except the models is measured again each time, on held-out documents. This needs
PostgreSQL, because the search for affected code runs in it. Results of a model come from recorded
runs, because calls cost money. They are refused if the prompt, the rules, the search or the
documents changed since then.

Usage: uv run --project backend python evals/publish.py [--check]
       uv run --project backend python evals/publish.py --model-runs FILE...
       uv run --project backend python evals/publish.py --search-run FILE [PAID]
       uv run --project backend python evals/publish.py --impact-runs FILE...
       uv run --project backend python evals/publish.py --ebt-runs FILE FILE
       uv run --project backend python evals/publish.py --company-runs FILE...

`--check` only compares, and fails if the published file is out of date.
`--model-runs` first replaces the recorded results with these files from evals/runs. `--search-run`
does the same for search by meaning, with one file of `run_retrieval.py --embedder`. If all its
vectors were known already, PAID is the earlier run that asked the model for them. And
`--impact-runs` for the check of suggested files, with one file of `run_impact.py --model` per set.
`--ebt-runs` takes one file of `run_ebt.py` without and one with `--libraries`. They are free, but
the public dataset is not in this repository, so its totals are recorded too. `--company-runs` takes
one file of `run_company.py --model` for each set of whole documents.
"""

import importlib.metadata
import json
import math
import sys
from collections import Counter
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

from company_documents import load_documents
from run_alignment import EVALS, by_alignment, by_label, links, load_cases
from run_alignment import measure as measure_alignment
from run_changes import by_numbers, by_rules, by_text, load_pairs
from run_changes import measure as measure_changes
from run_company import SYSTEMS as COMPANY_SYSTEMS
from run_company import digests as company_digests
from run_company import load_cases as load_company
from run_company import measure as measure_company
from run_ebt import SHA256 as EBT_FILES
from run_impact import (
    by_the_earlier_amount,
    by_trusting_the_search,
    list_suggestions,
)
from run_impact import measure as measure_impact
from run_issues import CASES, FAILURES
from run_issues import measure as measure_issues
from run_library import SYSTEMS as LIBRARY_SYSTEMS
from run_library import load_cases as load_library
from run_library import measure as measure_library
from run_pdf import LAYOUTS, by_lines
from run_pdf import run as run_pdf
from run_retrieval import LIBRARIES, open_cases
from run_retrieval import SYSTEMS as RETRIEVAL_SYSTEMS
from run_retrieval import measure as measure_retrieval

from specdiff.compare.changes import CHANGE_RULES_VERSION
from specdiff.compare.clues import CLUES_VERSION
from specdiff.compare.documents import Passage, compare_documents, read_passages
from specdiff.compare.impact import PROMPT_VERSION as IMPACT_PROMPT_VERSION
from specdiff.compare.impact import SCHEMA_VERSION as IMPACT_SCHEMA_VERSION
from specdiff.compare.judgement import PROMPT_VERSION, SCHEMA_VERSION
from specdiff.ingest.repository import INDEXER_VERSION
from specdiff.ingest.requirements import parse_requirements
from specdiff.ingest.secrets import SECRETS_VERSION
from specdiff.meaning import TEXT_VERSION
from specdiff.quality import (
    QUALITY_FILE,
    Measurement,
    ModelSpeed,
    NotMeasured,
    Quality,
    Result,
    SearchMethod,
    SearchMethods,
)
from specdiff.storage.search import SEARCH_VERSION

MILLISECONDS = "milliseconds for one change (median)"
METHOD_KEYS = (
    "found in the first 5",
    "found in the first 10",
    "found in the first 20",
    "affected among the first 10 listed",
    "MRR",
)
# In this order on the screen. True if a model must be asked.
METHODS: tuple[tuple[str, str, Literal["baseline", "rules", "ai"], bool], ...] = (
    ("shared words", "Counting shared words", "baseline", False),
    ("plain text search", "PostgreSQL text search", "baseline", False),
    ("search", "SpecDiff", "rules", False),
    ("meaning alone", "Meaning only", "ai", True),
    ("search with meaning", "SpecDiff, with meaning", "ai", True),
)
MODEL_RUNS = EVALS / "model-results.json"
SEARCH_RUN = EVALS / "search-results.json"
IMPACT_RUNS = EVALS / "impact-results.json"
EBT_RUNS = EVALS / "ebt-results.json"
COMPANY_RUNS = EVALS / "company-results.json"
# The misses of `heldout` have been read, and its pairs helped to choose the rules.
CHANGE_SPLITS = ("heldout-2", "heldout-3", "heldout-4")
COMPANY_SPLITS = ("heldout", "heldout-2")
# The documents of `heldout` were measured as PDF before the last fix, so they are left out here.
PDF_SPLIT = "heldout-2"
# The first set, `heldout`, led to a fix, so it is no longer unseen and is left out here.
LIBRARY_SPLIT = "heldout-2"
RETRIEVAL_SPLIT = "heldout-2"
NEW_SPLIT = "short-heldout"
IMPACT_SPLITS = ("heldout-2", "heldout-3")
LIMITS = (
    "Except for one public dataset, which is named, these documents are synthetic. An AI agent "
    "wrote and labeled them, and no person has reviewed the labels. The numbers show how the "
    "method works, not how well it does on your documents."
)


def digests(split: str) -> dict[str, str]:
    return {
        path.stem: sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for path in sorted((EVALS / "changes" / split).glob("*.json"))
    }


def first_number(text: object) -> int:
    return int(str(text).split()[0])


def record_model_runs(paths: list[str]) -> None:
    runs: list[dict[str, Any]] = []
    before = json.loads(MODEL_RUNS.read_text(encoding="utf-8"))
    for name in sorted(paths):
        run = json.loads(Path(name).read_text(encoding="utf-8"))
        if float(run["spent in this run"]) == 0:  # All answers are from the earlier runs.
            dates = [x["date"] for x in before if x["split"] == run["split"]]
            run["date"] = next(iter(dates), run["date"])
        both = run["results"]["both"]
        runs.append(
            {
                "split": run["split"],
                "date": run["date"][:10],
                "model": run["model"],
                "versions": run["versions"],
                "files": run["files"],
                "calls": run["calls"],
                "dollars": run["cost of these calls"],
                "median_seconds": run["seconds (median, longest)"][0],
                "real_changes_found": first_number(both["real changes proven"]),
                "real_changes_hidden": both["real changes hidden"],
                "false_alarms": first_number(both["false alarms"]),
                "rewording_recognized": first_number(both["rewording recognized"]),
            }
        )
    MODEL_RUNS.write_text(json.dumps(runs, indent=1) + "\n", encoding="utf-8", newline="\n")


def round_up(dollars: str, questions: int) -> float:
    """To a power of ten, because a more exact number would say more than was measured."""
    return float(f"1e{math.ceil(math.log10(float(dollars) / questions))}")


def record_search_run(name: str, paid_name: str) -> None:
    run, paid = (json.loads(Path(x).read_text(encoding="utf-8")) for x in (name, paid_name))
    table = run["results"]["search with meaning"]
    # Their versions may differ, because the results are compared one by one.
    same = ("split", "space", "libraries", "sha256")
    if any(run[key] != paid[key] for key in same) or any(
        run["results"][system][key] != value
        for system, results in paid["results"].items()
        for key, value in results.items()
        if key != MILLISECONDS
    ):
        raise SystemExit("These two runs do not have the same results.")
    seconds = paid["usage"]["seconds for one question (median, longest)"]
    if seconds is None:
        raise SystemExit("Also name the run that asked the model, because this one did not.")
    nothing = str(table["changes that affect nothing"]).split(" of ")[1].split(",")[0]
    questions = len(table["details"]) + int(nothing)
    recorded = {
        "date": paid["date"][:10],
        **{key: run[key] for key in ("split", "space", "versions", "libraries", "sha256")},
        **{key: table[key] for key in ("found in the first 10", "changes that affect nothing")},
        # The run also sent the pieces of the projects, so one question cost less than this.
        "highest dollars for one question": round_up(paid["usage"]["dollars"], questions),
        "seconds for one question": seconds[0],
        "methods": {
            system: {key: results[key] for key in (*METHOD_KEYS, MILLISECONDS)}
            for system, results in run["results"].items()
        },
    }
    text = json.dumps(recorded, indent=1) + "\n"
    SEARCH_RUN.write_text(text, encoding="utf-8", newline="\n")


def project_state(split: str) -> dict[str, dict[str, str]]:
    """What the results on these projects depend on, besides SpecDiff itself."""
    return {
        "libraries": {name: importlib.metadata.version(name) for name in LIBRARIES},
        "sha256": {
            path.name: sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for path in sorted((EVALS / "retrieval" / split).glob("*.*"))
        },
    }


def record_impact_runs(paths: list[str]) -> None:
    runs = []
    before = json.loads(IMPACT_RUNS.read_text(encoding="utf-8")) if IMPACT_RUNS.exists() else []
    for name in paths:
        run = json.loads(Path(name).read_text(encoding="utf-8"))
        if float(run["spent in this run"]) == 0:  # All answers are from the earlier run.
            dates = [x["date"] for x in before if x["split"] == run["split"]]
            run["date"] = next(iter(dates), run["date"])
        keys = ("split", "model", "versions", "libraries", "sha256", "results checked")
        runs.append(
            {
                "date": run["date"][:10],
                **{key: run[key] for key in keys},
                "table": run["results"][f"asking {run['model']}"],
            }
        )
    runs.sort(key=lambda run: str(run["split"]))
    IMPACT_RUNS.write_text(json.dumps(runs, indent=1) + "\n", encoding="utf-8", newline="\n")


def load_impact_runs() -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = json.loads(IMPACT_RUNS.read_text(encoding="utf-8"))
    versions = [CLUES_VERSION, SEARCH_VERSION, IMPACT_PROMPT_VERSION, IMPACT_SCHEMA_VERSION]
    fits = [run["split"] for run in runs] == list(IMPACT_SPLITS) and all(
        run["versions"] == versions
        and {key: run[key] for key in ("libraries", "sha256")} == project_state(run["split"])
        for run in runs
    )
    if not fits or len({run["model"] for run in runs}) != 1:
        raise SystemExit(
            f"The recorded check of suggested files does not fit any more. Run evals/run_impact.py "
            f"--model again for {' and '.join(IMPACT_SPLITS)} (it costs money), then publish.py "
            "--impact-runs."
        )
    return runs


def record_ebt_runs(paths: list[str]) -> None:
    runs = [json.loads(Path(name).read_text(encoding="utf-8")) for name in paths]
    runs.sort(key=lambda run: bool(run["libraries"]))
    if [bool(run["libraries"]) for run in runs] != [False, True]:
        raise SystemExit("Give one run without and one with --libraries.")
    kept = ("date", "source", "sha256", "versions", "libraries", "files", "pieces", "requirements")
    recorded = [
        {key: run[key] for key in kept}
        | {
            "results": {
                kind: {
                    title: {key: value for key, value in table.items() if key != "ranks"}
                    for title, table in tables.items()
                }
                for kind, tables in run["results"].items()
            }
        }
        for run in runs
    ]
    EBT_RUNS.write_text(json.dumps(recorded, indent=1) + "\n", encoding="utf-8", newline="\n")


def load_ebt_runs() -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = json.loads(EBT_RUNS.read_text(encoding="utf-8"))
    versions = [INDEXER_VERSION, CLUES_VERSION, SEARCH_VERSION]
    if any(run["versions"] != versions or run["sha256"] != EBT_FILES for run in runs):
        raise SystemExit(
            "The recorded results on EBT are for another version of the search. Run "
            "evals/run_ebt.py again, without and with --libraries (it is free), then publish.py "
            "--ebt-runs."
        )
    return runs


def load_search_run() -> dict[str, Any]:
    run: dict[str, Any] = json.loads(SEARCH_RUN.read_text(encoding="utf-8"))
    provider, model, *versions = run["space"].split(":")
    now = {
        "split": RETRIEVAL_SPLIT,
        "space": ":".join((provider, model, TEXT_VERSION, SECRETS_VERSION)),
        "versions": [INDEXER_VERSION, CLUES_VERSION, SEARCH_VERSION],
        **project_state(RETRIEVAL_SPLIT),
    }
    changed = [key for key, value in now.items() if run[key] != value]
    if changed or provider == "simulated" or not versions:
        raise SystemExit(
            f"The recorded search by meaning does not fit any more ({', '.join(changed)}). Run "
            "evals/run_retrieval.py --embedder again (it can cost money), then publish.py "
            "--search-run."
        )
    return run | {"model": model}


def needless(table: Mapping[str, object]) -> str:
    counts = str(table["changes that affect nothing"]).split(" for ")[1].split(",")[0]
    return f"Suggested something for {counts} changes that affect nothing"


def share(system: str, role: str, right: int, total: int, mistakes: str | None = None) -> Result:
    return Result.model_validate(
        {
            "system": system,
            "role": role,
            "value": round(right / total, 4),
            "counts": f"{right} of {total}",
            "mistakes": mistakes,
        }
    )


def count(number: int, one: str) -> str:
    return f"{number} {one}{'' if number == 1 else 's'}"


def matching() -> Measurement:
    cases = load_cases("heldout")
    results = []
    systems = (("Same label", "baseline", by_label), ("SpecDiff", "rules", by_alignment))
    for name, role, system in systems:
        found = measure_alignment(cases, system)
        results.append(
            Result.model_validate(
                {
                    "system": name,
                    "role": role,
                    "value": found["f1"],
                    "counts": f"F1 {found['f1']}",
                    "mistakes": found["links"],
                }
            )
        )
    total = sum(len(links(case.groups)) for case in cases)
    return Measurement(
        id="matching",
        title="Matching requirements that were renumbered, moved, split or merged",
        measure="F1, which counts both wrong and missed matches",
        target=0.90,
        cases=f"{total} matches in {len(cases)} documents",
        results=tuple(results),
    )


def changes(runs: list[dict[str, object]]) -> tuple[Measurement, Measurement]:
    pairs = [pair for split in CHANGE_SPLITS for pair in load_pairs(split)]
    real = sum(pair[3] == "material" for pair in pairs)
    reworded = sum(pair[3] == "non_material" for pair in pairs)
    found_results, same_results = [], []
    systems = (
        ("Any difference in the text", "baseline", by_text),
        ("Different numbers", "baseline", by_numbers),
        ("SpecDiff, rules only", "rules", by_rules),
    )
    for name, role, system in systems:
        table = measure_changes(pairs, system)
        alarms = count(first_number(table["false alarms"]), "false alarm")
        hidden = f"{table['real changes hidden']} called harmless"
        found = first_number(table["real changes proven"])
        same = first_number(table["rewording recognized"])
        found_results.append(share(name, role, found, real, f"{hidden}, {alarms}"))
        same_results.append(share(name, role, same, reworded))

    # The worst of the runs on each set, because a model does not always answer the same.
    def worst(name: str, choose: Callable[[list[int]], int]) -> int:
        return sum(
            choose([int(str(run[name])) for run in runs if run["split"] == split])
            for split in CHANGE_SPLITS
        )

    title = f"SpecDiff, rules and {runs[0]['model']}"
    mistakes = (
        f"{worst('real_changes_hidden', max)} called harmless, "
        f"{count(worst('false_alarms', max), 'false alarm')}"
    )
    found_results.append(share(title, "ai", worst("real_changes_found", min), real, mistakes))
    same_results.append(share(title, "ai", worst("rewording_recognized", min), reworded))
    note = (
        "The rules leave what they cannot prove to the model or to a person. "
        "For the model, this is the worst of its runs."
    )
    return (
        Measurement(
            id="changes",
            title="Finding changes that alter the meaning",
            measure="Share of real changes found",
            target=0.95,
            cases=f"{real} real changes among {len(pairs)} sentence pairs",
            results=tuple(found_results),
            note=note,
        ),
        Measurement(
            id="rewording",
            title="Recognizing text that was only reworded",
            measure="Share of harmless edits recognized",
            target=None,
            cases=f"{reworded} harmless edits among the same pairs",
            results=tuple(same_results),
        ),
    )


def recognition() -> Measurement:
    cases = load_library(LIBRARY_SPLIT)
    names = {
        "same file name": ("Same file name", "baseline"),
        "same title": ("Same title", "baseline"),
        "recognition": ("SpecDiff", "rules"),
    }
    results = []
    for key, system in LIBRARY_SYSTEMS.items():
        table = measure_library(cases, system)
        right, total = (int(x) for x in str(table["suggested the right document"]).split(" of "))
        wrong = first_number(table["suggested a wrong document"])
        first = first_number(table["asked, with the right one first"])
        mistakes = count(wrong, "wrong suggestion")
        if first:
            mistakes += f", {first} more listed first for a person to choose"
        asked, new = str(table["asked although new"]).split(" of ")
        if asked != "0":
            mistakes += f", and a needless question for {asked} of {new} new documents"
        results.append(share(*names[key], right, total, mistakes))
    replaced = sum(case.wanted is not None for case in cases)
    return Measurement(
        id="recognition",
        title="Recognizing which stored document a new file replaces",
        measure="Share suggested without a question",
        target=None,
        cases=f"{replaced} replacements and {len(cases) - replaced} new documents",
        results=tuple(results),
        note="You always confirm the suggestion before anything is stored. An earlier test showed "
        "3 wrong suggestions in 24 cases. This is a new test, made after that was fixed.",
    )


def record_company_runs(paths: list[str]) -> None:
    runs = [json.loads(Path(name).read_text(encoding="utf-8")) for name in paths]
    keys = ("model", "versions", "open questions", "answers", "calls")
    recorded = [
        {
            "split": run["split"],
            "date": run["date"][:10],
            "sha256": run["sha256"],
            **{key: run["model"][key] for key in keys},
        }
        for run in sorted(runs, key=lambda run: str(run["split"]))
    ]
    COMPANY_RUNS.write_text(json.dumps(recorded, indent=1) + "\n", encoding="utf-8", newline="\n")


def load_company_runs() -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = json.loads(COMPANY_RUNS.read_text(encoding="utf-8"))
    versions = [CHANGE_RULES_VERSION, PROMPT_VERSION, SCHEMA_VERSION]
    if [run["split"] for run in runs] != list(COMPANY_SPLITS) or any(
        run["versions"] != versions or run["sha256"] != company_digests(run["split"])
        for run in runs
    ):
        raise SystemExit(
            f"The recorded answers about whole documents do not fit any more. Run "
            f"evals/run_company.py --model again for {' and '.join(COMPANY_SPLITS)} (it can cost "
            "money), then publish.py --company-runs."
        )
    return runs


def company_documents(runs: list[dict[str, Any]]) -> Measurement:
    load_company("dev")  # Fails if a Word file and its source differ. Reading the others does too.
    cases = [case for split in COMPANY_SPLITS for case in load_company(split)]
    names = {
        "text comparison": ("Any difference in the text", "baseline"),
        "SpecDiff": ("SpecDiff, rules only", "rules"),
    }

    def row(name: str, role: str, named: int, asked: int, hidden: int, needless: int) -> Result:
        """`needless` counts the harmless and unchanged passages that a reader has to look at."""
        mistakes = (
            f"{named} of {real} real changes named, {asked} left as a question, "
            f"{hidden} called harmless"
        )
        return share(name, role, named + asked, named + asked + needless, mistakes)

    passages = sum(len(case.document.links) for case in cases)
    real = sum(
        link.effect not in ("same", "harmless") for case in cases for link in case.document.links
    )
    results, counts = [], (0, 0, 0, 0)
    for key, system in COMPANY_SYSTEMS.items():
        table = measure_company(cases, system)
        right, total = (
            int(x) for x in str(table["really changed among all that was raised"]).split(" of ")
        )
        asked = first_number(table["real changes left as a question"])
        hidden = first_number(table["real changes hidden"])
        counts = (right - asked, asked, hidden, total - right)
        results.append(row(*names[key], *counts))
    # The model is asked what SpecDiff, the last of these, left open.
    said: Counter[tuple[str, str]] = Counter()
    for run in runs:
        for about, answers in run["answers"].items():
            for answer, number in answers.items():
                said[about.split(",")[0], answer] += number
    named, asked, hidden, needless = counts
    more, wrong = said["real", "material"], said["real", "non_material"]
    results.append(
        row(
            f"SpecDiff, rules and {runs[0]['model']}",
            "ai",
            named + more,
            asked - more - wrong,
            hidden + wrong,
            needless - said["harmless", "non_material"] - said["same", "non_material"],
        )
    )
    return Measurement(
        id="company",
        title="Reading only what matters in whole company documents",
        measure="Share of the passages raised for a reader that really changed",
        target=None,
        cases=f"{passages} passages with {real} real changes, in {len(cases)} Word documents",
        results=tuple(results),
        note="Policies, contracts, a safety code, a continuity plan and software requirements of "
        "organizations that do not exist. What the rules cannot prove becomes a question, for a "
        "person or the AI. Six of the documents were measured once, with nothing changed "
        "afterwards. On the four others, the first try also raised 9 unchanged clauses, only "
        "because their numbers moved. That was fixed with two other documents.",
    )


def pdf_files() -> Measurement:
    results = [run_pdf(PDF_SPLIT, layout) for layout in LAYOUTS]
    wanted, found, extra = (
        sum(int(str(result[key])) for result in results)
        for key in ("wanted", "found", "passages that are not in the source")
    )
    same = sum(
        result.get("comparison of those") == result.get("the same with the Word files")
        for result in results
    )
    files = 2 * len(load_documents(PDF_SPLIT)) * len(LAYOUTS)
    return Measurement(
        id="pdf",
        title="Reading PDF files",
        measure="Share of clauses, headings and rows read as one passage with exactly its words",
        target=None,
        cases=f"{wanted} passages in {files} PDF files, in {len(LAYOUTS)} layouts",
        results=(
            share("Line by line, as a simple reader does", "baseline", by_lines(PDF_SPLIT), wanted),
            share("SpecDiff", "rules", found, wanted, f"{count(extra, 'fragment')} too many"),
        ),
        note="Six of the documents of the test above, saved by Word and printed by a browser "
        f"with justified text and with two columns. In {same} of {len(LAYOUTS)} layouts, comparing "
        "the PDF files gives the same result as comparing the Word files. They were new to "
        "SpecDiff, and this is the first try. Before, four other documents gave 1,009 of 1,011 on "
        "the first try, with 44 fragments too many. Files from other programs can be harder. Scans "
        "are refused.",
    )


def new_requirements() -> Measurement:
    results = []
    with open_cases(NEW_SPLIT) as cases:
        for key, system, role, asks_model in METHODS:
            if asks_model:
                continue
            table = measure_retrieval(cases, RETRIEVAL_SYSTEMS[key])
            right, total = (int(x) for x in str(table["found in the first 10"]).split(" of "))
            results.append(share(system, role, right, total))
        changes = sum(bool(case.affected) for case in cases)
        projects = {case.project.name for case in cases}
    with open_cases(NEW_SPLIT, alone=True) as cases:
        words, alone = (
            measure_retrieval(cases, RETRIEVAL_SYSTEMS[key]) for key in ("shared words", "search")
        )
    return Measurement(
        id="new",
        title="Finding what a new, short requirement concerns",
        measure="Share of the places that belong to it among the first 10 results",
        target=0.80,
        cases=f"{total} places for {changes} requirements in {len(projects)} projects",
        results=tuple(results),
        note="These requirements have no earlier version and only a few telling words. Again, the "
        "projects are hidden among library code. Without it, SpecDiff finds "
        f"{alone['found in the first 10']} and counting shared words "
        f"{words['found in the first 10']}. Of the results that SpecDiff lists there, "
        f"{alone['affected among the first 10 listed']} are right, so a person must check them. "
        "It also suggests something for requirements that concern nothing.",
    )


def affected(recorded: dict[str, Any]) -> tuple[Measurement, SearchMethods]:
    names = {
        "shared words": ("Counting shared words", "baseline"),
        "plain text search": ("PostgreSQL text search", "baseline"),
        "search": ("SpecDiff", "rules"),
    }
    results = []
    # The misses of the first set, `heldout`, have been read, so it no longer shows what happens
    # with new projects. Its result is still told.
    with open_cases("heldout") as cases:
        earlier = measure_retrieval(cases, RETRIEVAL_SYSTEMS["search"])["found in the first 10"]
    with open_cases(RETRIEVAL_SPLIT) as cases:
        for key, system in RETRIEVAL_SYSTEMS.items():
            table = measure_retrieval(cases, system)
            if any(table[x] != recorded["methods"][key][x] for x in METHOD_KEYS):
                raise SystemExit(f"The recorded search run has other results for {key}.")
            right, total = (int(x) for x in str(table["found in the first 10"]).split(" of "))
            results.append(share(*names[key], right, total, needless(table)))
        changes = sum(bool(case.affected) for case in cases)
        projects = {case.project.name: len(case.project.pieces) for case in cases}
    right, total = (int(x) for x in recorded["found in the first 10"].split(" of "))
    results.append(
        share(f"SpecDiff, with {recorded['model']}", "ai", right, total, needless(recorded))
    )
    tested = f"{total} places for {changes} changes in {len(projects)} projects"
    measurement = Measurement(
        id="affected",
        title="Finding code, tests and documents that a change affects",
        measure="Share of affected places among the first 10 results",
        target=0.80,
        cases=tested,
        results=tuple(results),
        note=f"Each small project is hidden among the code of {len(LIBRARIES)} real libraries, "
        f"about {round(max(projects.values()), -3):,} pieces in all. The libraries are about other "
        "subjects, so a large real project may be harder. The list usually has more results than "
        "affected places, so a person must check it. These projects were written later. On the "
        f"first ones, SpecDiff found {earlier} without a model. The model searches by meaning, "
        "which is off until you choose one.",
    )
    return measurement, SearchMethods(
        cases=tested,
        methods=tuple(search_method(recorded, *item) for item in METHODS),
        note="Meaning only did a little better here than both together. SpecDiff still uses both, "
        "because text search shows the exact words and works without the model. Before the first "
        "question, a model must read the whole repository once. For all of these tests together, "
        "that cost less than $0.06. Times are from one computer and include about "
        f"{recorded['seconds for one question']} s for the answer of the model.",
    )


def search_method(
    recorded: dict[str, Any],
    key: str,
    system: str,
    role: Literal["baseline", "rules", "ai"],
    asks_model: bool,
) -> SearchMethod:
    table = recorded["methods"][key]

    def part(name: str) -> float:
        right, total = (int(x) for x in str(table[name]).split(" of "))
        return round(right / total, 4)

    waiting = 1000 * recorded["seconds for one question"] if asks_model else 0
    return SearchMethod(
        system=system,
        role=role,
        found_5=part("found in the first 5"),
        found_10=part("found in the first 10"),
        found_20=part("found in the first 20"),
        useful=part("affected among the first 10 listed"),
        first_right=table["MRR"],
        milliseconds=round(table[MILLISECONDS] + waiting),
        highest_dollars=recorded["highest dollars for one question"] if asks_model else 0,
    )


def public_benchmark(runs: list[dict[str, Any]]) -> Measurement:
    alone, hidden = runs
    results = []
    for key, system, role, asks_model in METHODS:
        if asks_model:
            continue
        table, among = (run["results"]["tests"][key] for run in (alone, hidden))
        mistakes = f"{among['found in the first 10']} when hidden among library code"
        results.append(
            share(system, role, table["found in the first 10"], table["links"], mistakes)
        )
    table = alone["results"]["tests"]["search"]
    low, high = (round(100 * x) for x in table["95% interval of recall@10"])
    code = alone["results"]["code through a test"]["search"]
    return Measurement(
        id="public",
        title="Finding the tests of a requirement in a public dataset",
        measure="Share of the tests that belong to a requirement among the first 10 files",
        target=0.80,
        cases=f"{table['links']} links of {table['requirements']} requirements to tests, "
        f"{alone['files']} files",
        results=tuple(results),
        note="EBT, by Cleland-Huang, Chang and Christensen (2003). People made its links, not the "
        f"author of SpecDiff. SpecDiff reaches the target ({low}% to {high}% is plausible), but it "
        "is not better than simple search here. There are few files, so each method was also tried "
        "with them hidden among the code of real libraries. The dataset links code only to tests. "
        "Of the code that belongs to a requirement through a test, SpecDiff finds "
        f"{code['found in the first 10']} of {code['links']}.",
    )


def only_once() -> Measurement:
    names = {"trying again": ("Trying again after a failure", "baseline")}
    results = []
    for key, table in measure_issues().items():
        system, role = names.get(key, (key, "rules"))
        many = f"{count(table['too many'], 'issue')} too many, {table['missing']} missing"
        results.append(share(system, role, table["exactly one"], table["cases"], many))
    return Measurement(
        id="once",
        title="Creating an approved issue only once",
        measure="Share of cases that end with exactly one issue",
        target=1.0,
        cases=f"{len(CASES)} cases in which one or two attempts fail, in every order of "
        f"{len(FAILURES)} failures",
        results=tuple(results),
        note="Tested with a stand-in for GitHub on the same computer. A second issue is still "
        "possible if a computer sleeps for over a minute exactly while it sends one.",
    )


def checking(runs: list[dict[str, Any]]) -> Measurement:
    items = []
    for split in IMPACT_SPLITS:
        with open_cases(split) as cases:
            items.append(list_suggestions(cases))
    systems = (
        ("Trusting the whole list", "baseline", by_trusting_the_search),
        ("Only results with the earlier amount", "baseline", by_the_earlier_amount),
    )
    tables = [
        (name, role, [measure_impact(part, [system(x) for x in part]) for part in items])
        for name, role, system in systems
    ]
    tables.append((f"Asking {runs[0]['model']}", "ai", [run["table"] for run in runs]))
    if [len(part) for part in items] != [run["results checked"] for run in runs]:
        raise SystemExit(
            "The search lists other results than those that the model was asked about."
        )

    results = []
    affected = sum(item.is_affected for part in items for item in part)
    for name, role, parts in tables:
        pairs = [str(x["of these, really affected (precision)"]).split(" of ") for x in parts]
        right, kept = (sum(int(pair[side]) for pair in pairs) for side in (0, 1))
        left = sum(int(str(x["left to a person"])) for x in parts)
        mistakes = f"Kept {right} of {affected} results that need work"
        if left:
            mistakes += f", and could not tell for {left}"
        results.append(share(name, role, right, kept, mistakes))
    return Measurement(
        id="checking",
        title="Telling which suggested files really need work",
        measure="Share of the results it points out that really need work",
        target=0.40,
        cases=f"{affected} results that need work among {sum(map(len, items))}",
        results=tuple(results),
        note="These are the first 10 results of the text search for each change. Most others "
        "are code of libraries about other subjects, which is easy to dismiss, so a real project "
        "may be harder. The model is asked only when you press “Ask AI” beside a file, which is "
        "off until you turn it on.",
    )


def quotes() -> Measurement:
    """Count the quoted words that are found again at exactly the place that is shown."""
    right = total = pairs = 0
    for old, new in document_pairs():
        pairs += 1
        texts = [data.decode() for data in (old, new)]
        sides: list[tuple[Passage, ...]] = [
            read_passages(parse_requirements(data, "markdown"), data, "markdown")
            for data in (old, new)
        ]
        for row in compare_documents(*sides).rows:
            for item in row.assessment.differences if row.assessment else ():
                for quote, text in zip((item.old, item.new), texts, strict=True):
                    if quote is not None:
                        exact = text[quote.char_start : quote.char_end]
                        total += 1
                        right += " ".join(exact.split()) == quote.text
    return Measurement(
        id="quotes",
        title="Quoting changed words at their exact place",
        measure="Share of quotes found again in the original file",
        target=1.0,
        cases=f"{total} quotes in {pairs} pairs of documents",
        results=(share("SpecDiff", "rules", right, total),),
    )


def document_pairs() -> list[tuple[bytes, bytes]]:
    pairs = []
    for folder in sorted((EVALS / "alignment").glob("*/*/")):
        pairs.append(((folder / "v1.md").read_bytes(), (folder / "v2.md").read_bytes()))
    for split in ("dev", "heldout", "heldout-2"):
        for case in load_library(split):
            if case.wanted is not None:
                stored = next(item for item in case.stored if item.name == case.wanted)
                pairs.append((stored.text.encode(), case.upload.text.encode()))
    return pairs


def build() -> Quality:
    runs = json.loads(MODEL_RUNS.read_text(encoding="utf-8"))
    versions = [CHANGE_RULES_VERSION, PROMPT_VERSION, SCHEMA_VERSION]
    for run in runs:
        if run["versions"] != versions or run["files"] != digests(run["split"]):
            raise SystemExit(
                f"The recorded model results are for {run['versions']} and other documents. Run "
                "evals/run_model.py again (it costs money), then publish.py --model-runs."
            )
    if {run["split"] for run in runs} != set(CHANGE_SPLITS):
        raise SystemExit(f"Record model results for each of {CHANGE_SPLITS}.")
    search, impact, ebt = load_search_run(), load_impact_runs(), load_ebt_runs()
    company = load_company_runs()
    # These wait for databases of their own, so they do not have to wait for each other.
    with ThreadPoolExecutor(3) as pool:
        waiting = pool.submit(affected, search), pool.submit(checking, impact)
        new = pool.submit(new_requirements)
        once = pool.submit(only_once)
        (found, methods), checked = waiting[0].result(), waiting[1].result()
    calls = sum(run["calls"] for run in runs)
    seconds = sorted(run["median_seconds"] for run in runs)
    return Quality(
        model_measured_on=max(run["date"] for run in (*runs, *company, search, *impact)),
        limits=LIMITS,
        measurements=(
            *changes(runs),
            matching(),
            found,
            new.result(),
            public_benchmark(ebt),
            checked,
            company_documents(company),
            pdf_files(),
            recognition(),
            quotes(),
            once.result(),
        ),
        search_methods=methods,
        model_speed=ModelSpeed(
            model=runs[0]["model"],
            calls=calls,
            dollars_per_call=round(sum(float(run["dollars"]) for run in runs) / calls, 6),
            median_seconds=seconds[len(seconds) // 2],
        ),
        not_measured=(
            NotMeasured(
                title="Creating an issue on the real GitHub",
                target="Exactly one",
                reason="Needs a repository made for testing",
            ),
            NotMeasured(
                title="Results on real documents, labeled by people",
                target="The same targets as above",
                reason="Needs real documents and reviewers",
            ),
        ),
    )


def main() -> int:
    options = sys.argv[1:]
    if options[:1] == ["--model-runs"] and options[1:]:
        record_model_runs(options[1:])
    elif options[:1] == ["--search-run"] and len(options) in (2, 3):
        record_search_run(options[1], options[-1])
    elif options[:1] == ["--impact-runs"] and options[1:]:
        record_impact_runs(options[1:])
    elif options[:1] == ["--ebt-runs"] and len(options) == 3:
        record_ebt_runs(options[1:])
    elif options[:1] == ["--company-runs"] and options[1:]:
        record_company_runs(options[1:])
    elif options not in ([], ["--check"]):
        print(__doc__)
        return 2
    text = build().model_dump_json(indent=1) + "\n"
    if options == ["--check"]:
        if QUALITY_FILE.read_text(encoding="utf-8") != text:
            print("quality.json is out of date. Run evals/publish.py and review what changed.")
            return 1
        print("The published results match what the code does now.")
        return 0
    QUALITY_FILE.write_text(text, encoding="utf-8", newline="\n")
    for item in Quality.model_validate_json(text).measurements:
        print(f"\n{item.title} ({item.cases}), target {item.target}")
        for result in item.results:
            print(f"  {result.system}: {result.value:.1%}, {result.counts}; {result.mistakes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
