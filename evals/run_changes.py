"""Measure how well rules tell real changes from rewording.

Never calls a model. It counts what would be left for one, and the most that could cost.

Usage: uv run --project backend python evals/run_changes.py SPLIT [--details]
SPLIT is a folder in evals/changes: dev, heldout, heldout-2, heldout-3, hostile or hostile-2.
"""

import json
import sys
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256

from pydantic import SecretStr
from run_alignment import EVALS, LEDGERLITE, ROOT, git

from specdiff.compare.changes import CHANGE_RULES_VERSION, assess_change
from specdiff.compare.judgement import build_request, can_judge
from specdiff.compare.quantities import find_quantities
from specdiff.ingest.requirements import Requirement, parse_requirements
from specdiff.models.openai import PRICES, OpenAIProvider

SPLITS = ("dev", "heldout", "heldout-2", "heldout-3", "hostile", "hostile-2")
VERDICTS = ("material", "non_material", "uncertain")
# What the rules call a change, in the words of the evaluation sets. A new part of a list can be a
# new "scope" or a new "behavior", and the rules do not say which, so it names no type.
TYPES = {
    "amount": "threshold",
    "strength": "modality",
    "negation": "negation",
    "condition": "condition",
    "exception": "exception",
    "obligation": "behavior",
}

Answer = tuple[str, set[str]]
Pair = tuple[str, Requirement, Requirement, str, list[str]]


def by_text(old: Requirement, new: Requirement) -> Answer:
    """Simplest baseline: every difference in the text is a real change."""
    return ("non_material" if old.text == new.text else "material"), set()


def by_numbers(old: Requirement, new: Requirement) -> Answer:
    """Only a different amount is a real change."""
    same = Counter(find_quantities(old.text)) == Counter(find_quantities(new.text))
    return ("non_material", set()) if same else ("material", {"threshold"})


def by_rules(old: Requirement, new: Requirement) -> Answer:
    result = assess_change(old, new)
    types = {TYPES.get(item.kind) for item in result.differences if item.material}
    return result.verdict, {name for name in types if name}


SYSTEMS: dict[str, Callable[[Requirement, Requirement], Answer]] = {
    "any difference": by_text,
    "different numbers": by_numbers,
    "rules": by_rules,
}


def requirement(text: str) -> Requirement:
    lines = len(text.splitlines())
    return Requirement(None, None, (), text, " ".join(text.split()), 0, len(text), 1, lines)


def load_pairs(split: str) -> list[Pair]:
    pairs = []
    for path in sorted((EVALS / "changes" / split).glob("*.json")):
        for item in json.loads(path.read_text(encoding="utf-8"))["pairs"]:
            sides = requirement(item["old"]), requirement(item["new"])
            pairs.append((path.stem, *sides, item["verdict"], item["types"]))
    if split == "dev":
        key = json.loads((LEDGERLITE / "expected.json").read_text(encoding="utf-8"))
        sides_by_label = []
        for number in (1, 2):
            data = (LEDGERLITE / "specs" / f"security-v{number}.md").read_bytes()
            found = parse_requirements(data, "markdown").requirements
            sides_by_label.append({item.label: item for item in found})
        names = {
            "threshold_tightened": "threshold",
            "modality_strengthened": "modality",
            "behavior_added": "behavior",
        }
        for case in key["cases"]:
            if case["relationship"] == "same":
                old, new = sides_by_label[0][case["v1"][0]], sides_by_label[1][case["v2"][0]]
                types = [names[x] for x in case["change_types"] if x in names]
                pairs.append(("ledgerlite", old, new, case["materiality"], types))
    return pairs


def measure(pairs: list[Pair], system: Callable[..., Answer]) -> dict[str, object]:
    table: Counter[tuple[str, str]] = Counter()
    types: dict[str, Counter[str]] = {}
    mistakes = []
    for source, old, new, wanted, wanted_types in pairs:
        verdict, found_types = system(old, new)
        table[wanted, verdict] += 1
        for name in set(wanted_types) | found_types:
            outcome = (
                "right"
                if name in wanted_types and name in found_types
                else ("wrong" if name in found_types else "missed")
            )
            types.setdefault(name, Counter())[outcome] += 1
        if verdict != wanted or not found_types <= set(wanted_types):
            mistakes.append(
                {
                    "source": source,
                    "old": old.text,
                    "new": new.text,
                    "wanted": [wanted, sorted(wanted_types)],
                    "found": [verdict, sorted(found_types)],
                }
            )
    real = sum(table["material", x] for x in VERDICTS)
    claimed = sum(table[x, "material"] for x in VERDICTS)
    scores = []
    for name in VERDICTS:
        total = sum(table[name, x] + table[x, name] for x in VERDICTS)
        scores.append(2 * table[name, name] / total if total else 0.0)
    return {
        "real changes proven": f"{table['material', 'material']} of {real}",
        "real changes left uncertain": table["material", "uncertain"],
        "real changes hidden": table["material", "non_material"],
        "false alarms": f"{claimed - table['material', 'material']} of {claimed} claims",
        "rewording recognized": f"{table['non_material', 'non_material']} of "
        f"{sum(table['non_material', x] for x in VERDICTS)}",
        "macro F1": round(sum(scores) / len(scores), 3),
        "types": {name: dict(counts) for name, counts in sorted(types.items())},
        "table (wanted, found)": {" -> ".join(key): n for key, n in sorted(table.items())},
        "mistakes": mistakes,
    }


def left_for_a_model(pairs: list[Pair]) -> dict[str, object]:
    requests = [
        build_request(old, new, result)
        for _, old, new, _, _ in pairs
        if can_judge(old, new, result := assess_change(old, new))
    ]
    return {
        "pairs": len(requests),
        "highest possible cost in dollars": {
            model: str(sum(OpenAIProvider(SecretStr(""), model).highest_cost(x) for x in requests))
            for model in PRICES
        },
    }


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in SPLITS:
        print(__doc__)
        return 2
    split = sys.argv[1]
    pairs = load_pairs(split)
    started = time.perf_counter()
    results = {title: measure(pairs, system) for title, system in SYSTEMS.items()}
    files = sorted((EVALS / "changes" / split).glob("*.json"))
    record = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "split": split,
        "rules_version": CHANGE_RULES_VERSION,
        "revision": git("rev-parse", "HEAD"),
        "uncommitted_changes": bool(git("status", "--porcelain")),
        "seconds": round(time.perf_counter() - started, 3),
        "files": {
            path.stem: sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for path in files
        },
        "results": results,
        "left for a model": left_for_a_model(pairs),
    }
    runs = EVALS / "runs"
    runs.mkdir(exist_ok=True)
    path = runs / f"changes-{split}-{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"{split}: {len(pairs)} pairs")
    for title, result in results.items():
        print(f"\n{title}")
        for key, value in result.items():
            if key != "mistakes" and (title == "rules" or not isinstance(value, dict)):
                print(f"  {key}: {value}")
    print(f"\nleft for a model: {record['left for a model']}")
    if "--details" in sys.argv:
        print(json.dumps(results["rules"]["mistakes"], indent=1, ensure_ascii=False))
    print(f"\nFull results: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
