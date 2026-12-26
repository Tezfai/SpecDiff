"""Write the measured results that SpecDiff shows on its metrics screen.

Everything except the models is measured again each time, on held-out documents. This needs
PostgreSQL, because the search for affected code runs in it. Results of a model come from recorded
runs, because calls cost money. They are refused if the prompt, the rules, the search or the
documents changed since then.

Usage: uv run --project backend python evals/publish.py [--check]
       uv run --project backend python evals/publish.py --model-runs FILE...
       uv run --project backend python evals/publish.py --search-run FILE
       uv run --project backend python evals/publish.py --impact-runs FILE...

`--check` only compares, and fails if the published file is out of date.
`--model-runs` first replaces the recorded results with these files from evals/runs. `--search-run`
does the same for search by meaning, with one file of `run_retrieval.py --embedder`, and
`--impact-runs` for the check of suggested files, with one file of `run_impact.py --model` per set.
"""

import importlib.metadata
import json
import sys
from collections.abc import Callable, Mapping
from hashlib import sha256
from pathlib import Path
from typing import Any

from run_alignment import EVALS, by_alignment, by_label, links, load_cases
from run_alignment import measure as measure_alignment
from run_changes import by_numbers, by_rules, by_text, load_pairs
from run_changes import measure as measure_changes
from run_impact import (
    by_the_earlier_amount,
    by_trusting_the_search,
    list_suggestions,
)
from run_impact import measure as measure_impact
from run_library import SYSTEMS as LIBRARY_SYSTEMS
from run_library import load_cases as load_library
from run_library import measure as measure_library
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
)
from specdiff.storage.search import SEARCH_VERSION

MODEL_RUNS = EVALS / "model-results.json"
SEARCH_RUN = EVALS / "search-results.json"
IMPACT_RUNS = EVALS / "impact-results.json"
CHANGE_SPLITS = ("heldout", "heldout-2")
# The first set, `heldout`, led to a fix, so it is no longer unseen and is left out here.
LIBRARY_SPLIT = "heldout-2"
RETRIEVAL_SPLIT = "heldout-2"
IMPACT_SPLITS = ("heldout-2", "heldout-3")
LIMITS = (
    "These documents are synthetic. An AI agent wrote and labeled them, and no person has reviewed "
    "the labels. The numbers show how the method works, not how well it does on your documents."
)


def digests(split: str) -> dict[str, str]:
    return {
        path.stem: sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for path in sorted((EVALS / "changes" / split).glob("*.json"))
    }


def first_number(text: object) -> int:
    return int(str(text).split()[0])


def record_model_runs(paths: list[str]) -> None:
    runs = []
    for name in sorted(paths):
        run = json.loads(Path(name).read_text(encoding="utf-8"))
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


def record_search_run(name: str) -> None:
    run = json.loads(Path(name).read_text(encoding="utf-8"))
    table = run["results"]["search with meaning"]
    recorded = {
        "date": run["date"][:10],
        **{key: run[key] for key in ("split", "space", "versions", "libraries", "sha256")},
        **{key: table[key] for key in ("found in the first 10", "changes that affect nothing")},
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
    for name in paths:
        run = json.loads(Path(name).read_text(encoding="utf-8"))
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


def load_search_run() -> dict[str, str]:
    run: dict[str, str] = json.loads(SEARCH_RUN.read_text(encoding="utf-8"))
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


def affected(recorded: dict[str, str]) -> Measurement:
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
            right, total = (int(x) for x in str(table["found in the first 10"]).split(" of "))
            results.append(share(*names[key], right, total, needless(table)))
        changes = sum(bool(case.affected) for case in cases)
        projects = {case.project.name: len(case.project.pieces) for case in cases}
    right, total = (int(x) for x in recorded["found in the first 10"].split(" of "))
    results.append(
        share(f"SpecDiff, with {recorded['model']}", "ai", right, total, needless(recorded))
    )
    return Measurement(
        id="affected",
        title="Finding code, tests and documents that a change affects",
        measure="Share of affected places among the first 10 results",
        target=0.80,
        cases=f"{total} places for {changes} changes in {len(projects)} projects",
        results=tuple(results),
        note=f"Each small project is hidden among the code of {len(LIBRARIES)} real libraries, "
        f"about {round(max(projects.values()), -3):,} pieces in all. The libraries are about other "
        "subjects, so a large real project may be harder. The list usually has more results than "
        "affected places, so a person must check it. These projects were written later. On the "
        f"first ones, SpecDiff found {earlier} without a model. The model searches by meaning, "
        "which is off until you choose one.",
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
    search, impact = load_search_run(), load_impact_runs()
    calls = sum(run["calls"] for run in runs)
    seconds = sorted(run["median_seconds"] for run in runs)
    return Quality(
        model_measured_on=max(run["date"] for run in (*runs, search, *impact)),
        limits=LIMITS,
        measurements=(
            *changes(runs),
            matching(),
            affected(search),
            checking(impact),
            recognition(),
            quotes(),
        ),
        model_speed=ModelSpeed(
            model=runs[0]["model"],
            calls=calls,
            dollars_per_call=round(sum(float(run["dollars"]) for run in runs) / calls, 6),
            median_seconds=seconds[len(seconds) // 2],
        ),
        not_measured=(
            NotMeasured(
                title="Creating an issue only once, even after a retry",
                target="No duplicates",
                reason="Not built yet",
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
    elif options[:1] == ["--search-run"] and len(options) == 2:
        record_search_run(options[1])
    elif options[:1] == ["--impact-runs"] and options[1:]:
        record_impact_runs(options[1:])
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
