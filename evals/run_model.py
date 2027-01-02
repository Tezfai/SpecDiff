"""Measure a real model on the change pairs, alone and together with the rules. COSTS MONEY.

Usage: uv run --project backend python evals/run_model.py SPLIT MODEL TOTAL [--open] [--fresh]
       uv run --project backend python evals/run_model.py SPLIT MODEL --saved N

Needs SPECDIFF_OPENAI_API_KEY. TOTAL is in dollars and covers all runs ever recorded in
evals/runs/model-calls.jsonl, not only this one. Do not run two at once: each would miss what the
other spends. An answer in that file is used again for free, unless --fresh asks again to see how
much answers vary. --open asks only about the pairs that the rules leave open, like the product.

--saved is free: it takes the Nth answer that was saved for each pair that the rules leave open, and
stops if one is missing. Use it after a change of the rules, because they only decide which pairs
the model is asked about. It includes --open.
"""

import json
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Any

from run_alignment import EVALS, ROOT, git
from run_changes import SPLITS, Answer, by_rules, load_pairs, measure

from specdiff.compare.changes import CHANGE_RULES_VERSION, assess_change
from specdiff.compare.judgement import (
    PROMPT_VERSION,
    SCHEMA_VERSION,
    Judgement,
    build_request,
    can_judge,
    check_answer,
)
from specdiff.config import Settings
from specdiff.ingest.requirements import Requirement
from specdiff.models.openai import OpenAIProvider
from specdiff.models.provider import (
    InvalidAnswerError,
    ModelError,
    ModelRequest,
    fingerprint,
)

CALLS = EVALS / "runs" / "model-calls.jsonl"


class Asker:
    """Asks like the product does: one more call after an invalid answer or a short rate limit."""

    def __init__(
        self, provider: OpenAIProvider, total: Decimal, reuse: bool, saved: int | None = None
    ) -> None:
        self.provider = provider
        self.saved = saved
        self.total = total
        self.reuse = reuse
        self.lock = threading.Lock()
        self.calls: list[dict[str, Any]] = []
        if CALLS.exists():
            lines = CALLS.read_text(encoding="utf-8").splitlines()
            self.calls = [json.loads(line) for line in lines]
        self.spent = sum((Decimal(call["cost"]) for call in self.calls), Decimal(0))

    def ask[T](
        self, request: ModelRequest, check: Callable[[str], T]
    ) -> tuple[T | None, list[dict[str, Any]]]:
        """Return the checked answer, or None, and the recorded calls that led to it."""
        key = fingerprint(self.provider, request)
        known = [
            call
            for call in self.calls
            if self.reuse and call["key"] == key and call["outcome"] == "answer"
        ]
        if self.saved is not None:
            if len(known) < self.saved:
                raise SystemExit(f"There is no answer {self.saved} for one of the pairs.")
            known = known[self.saved - 1 : self.saved]
            return check(known[0]["text"]), known
        used = []
        for attempt in range(2):
            call = known[attempt] if attempt < len(known) else self._call(key, request)
            used.append(call)
            if call["outcome"] == "answer":
                try:
                    return check(call["text"]), used
                except InvalidAnswerError as error:
                    call["invalid"] = str(error)
            elif call["wait"] is None:
                break
            else:
                time.sleep(min(call["wait"], 20))
        return None, used

    def _call(self, key: str, request: ModelRequest) -> dict[str, Any]:
        highest = self.provider.highest_cost(request)
        with self.lock:
            if self.spent + highest > self.total:
                raise SystemExit(
                    f"Stopped: ${self.spent} is spent and another call may pass the limit."
                )
            self.spent += highest
        call: dict[str, Any] = {"key": key, "model": self.provider.model, "wait": None, "text": ""}
        started = time.perf_counter()
        try:
            reply = self.provider.ask(request)
            cost = self.provider.cost(reply)
            call |= {
                "outcome": reply.outcome,
                "text": reply.text,
                "reported_model": reply.reported_model,
                "input": reply.input_tokens,
                "cached": reply.cached_tokens,
                "output": reply.output_tokens,
            }
        except ModelError as error:
            cost = highest if error.may_have_cost else Decimal(0)
            call |= {"outcome": error.code, "wait": error.retry_after}
        call |= {
            "seconds": round(time.perf_counter() - started, 2),
            "cost": str(cost),
            "highest": str(highest),
        }
        with self.lock:
            self.spent += cost - highest
            self.calls.append(call)
            with CALLS.open("a", encoding="utf-8") as file:
                file.write(json.dumps(call, ensure_ascii=False) + "\n")
        return call


def types_of(answer: Judgement) -> set[str]:
    """In the words of the evaluation sets. The model has no word for negation."""
    return {name.split("_")[0] for name in answer.change_types} - {"clarification"}


def main() -> int:
    if len(sys.argv) < 4 or sys.argv[1] not in SPLITS:
        print(__doc__)
        return 2
    split, model = sys.argv[1], sys.argv[2]
    saved = int(sys.argv[4]) if sys.argv[3] == "--saved" else None
    total = Decimal(0) if saved else Decimal(sys.argv[3])
    only_open = saved is not None or "--open" in sys.argv
    settings = Settings()
    if settings.openai_api_key is None:
        print("Set SPECDIFF_OPENAI_API_KEY first.")
        return 2
    pairs = load_pairs(split)
    CALLS.parent.mkdir(exist_ok=True)
    provider = OpenAIProvider(settings.openai_api_key, model, settings.openai_effort)
    asker = Asker(provider, total, reuse="--fresh" not in sys.argv, saved=saved)
    before = asker.spent

    def ask(pair: tuple[str, Requirement, Requirement, Any]) -> tuple[Judgement | None, list[Any]]:
        old, new = pair[1], pair[2]
        found = assess_change(old, new)
        if only_open and not can_judge(old, new, found):
            return None, []
        request = build_request(old, new, found)
        return asker.ask(request, lambda text: check_answer(text, old, new))

    with ThreadPoolExecutor(6) as pool:
        asked = list(pool.map(ask, pairs))
    answers = {(pair[1], pair[2]): answer for pair, (answer, _) in zip(pairs, asked, strict=True)}

    def by_model(old: Requirement, new: Requirement) -> Answer:
        answer = answers[old, new]
        return (answer.verdict, types_of(answer)) if answer else ("uncertain", set())

    def by_both(old: Requirement, new: Requirement) -> Answer:
        found = by_rules(old, new)
        return by_model(old, new) if found[0] == "uncertain" else found

    results = {
        title: measure(pairs, system)
        for title, system in (("rules", by_rules), ("model", by_model), ("both", by_both))
        if title != "model" or not only_open
    }
    calls = [call for _, used in asked for call in used]
    seconds = sorted(call["seconds"] for call in calls)
    cost = sum((Decimal(call["cost"]) for call in calls), Decimal(0))
    record = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "split": split,
        "model": model,
        "reported models": sorted({str(call.get("reported_model")) for call in calls}),
        "effort": settings.openai_effort,
        "versions": [CHANGE_RULES_VERSION, PROMPT_VERSION, SCHEMA_VERSION],
        "revision": git("rev-parse", "HEAD"),
        "uncommitted_changes": bool(git("status", "--porcelain")),
        "files": {
            path.stem: sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for path in sorted((EVALS / "changes" / split).glob("*.json"))
        },
        "calls": len(calls),
        "outcomes": dict(Counter(call["outcome"] for call in calls)),
        "invalid answers": dict(Counter(call["invalid"] for call in calls if "invalid" in call)),
        "cost of these calls": str(cost),
        "highest estimate": str(sum(Decimal(call["highest"]) for call in calls)),
        "tokens": {name: sum(call.get(name, 0) for call in calls) for name in ("input", "output")},
        "seconds (median, longest)": [seconds[len(seconds) // 2], seconds[-1]],
        "spent in this run": str(asker.spent - before),
        "spent in all runs": str(asker.spent),
        "results": results,
    }
    path = EVALS / "runs" / f"model-{split}-{model}-{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")

    for key, value in record.items():
        if key not in ("results", "files"):
            print(f"{key}: {value}")
    for title, result in results.items():
        print(f"\n{title}")
        for key, value in result.items():
            if key != "mistakes":
                print(f"  {key}: {value}")
    if "--details" in sys.argv:
        print(json.dumps(results["both"]["mistakes"], indent=1, ensure_ascii=False))
    print(f"\nFull results: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
