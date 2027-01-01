"""Measure how well PDF files are read, with the synthetic company documents in three layouts.

`word` was saved by Word, `book` and `columns` were printed by a browser (`company_pages.py`). Every
clause, heading and row of the source must be found again as one passage with exactly its words. The
second table is that of `run_company.py`: what a reader would see when comparing both versions.

Usage: uv run --project backend python evals/run_pdf.py dev|heldout [--details]
Never look at the details of `heldout` before a next version is measured on it.
"""

import argparse
import json
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import Path

import pypdfium2 as pdfium
from company_documents import Document, Item, file_name, load_documents
from run_alignment import EVALS, git
from run_company import NUMBER, SPLITS, Case, by_specdiff, find_places, measure, read_file

from specdiff.compare.documents import Passage, read_passages
from specdiff.ingest.pdf import PDF_VERSION
from specdiff.ingest.requirements import parse_requirements

FILES = EVALS / "company" / "pdf"
LAYOUTS = ("word", "book", "columns")


def pdf_path(layout: str, document: Document, version: int) -> Path:
    return (FILES / layout / file_name(document, version)).with_suffix(".pdf")


def _texts(passage: Passage) -> set[str]:
    item = passage.item
    return {NUMBER.sub("", item.text), f"{item.label} {item.text}"}


def _same(text: str) -> str:
    # One layout shows its headings in capital letters, so the file holds capital letters.
    return " ".join(text.split()).lower()


def match(items: Sequence[Item], found: Sequence[set[str]]) -> dict[int, int]:
    """Where each passage of the source was found again with exactly its words, in order."""
    wanted = [_same(item.plain) for item in items]
    texts = [{_same(text) for text in options} for options in found]
    read = [
        next((text for text in sorted(options) if text in wanted), f"other {place}")
        for place, options in enumerate(texts)
    ]
    matcher = SequenceMatcher(None, wanted, read, autojunk=False)
    return {a + x: b + x for a, b, size in matcher.get_matching_blocks() for x in range(size)}


def by_lines(split: str) -> int:
    """How many passages are found if every line of a page counts as one."""
    found = 0
    for layout in LAYOUTS:
        for document in load_documents(split):
            for version, items in ((1, document.old), (2, document.new)):
                with pdfium.PdfDocument(pdf_path(layout, document, version).read_bytes()) as file:
                    pages = [page.get_textpage().get_text_range() for page in file]
                lines = [line for page in pages for line in page.splitlines()]
                found += len(match(items, [{line, NUMBER.sub("", line)} for line in lines]))
    return found


def run(split: str, layout: str) -> dict[str, object]:
    wanted = found = extra = 0
    cases, lost = [], []
    seconds = []
    for document in load_documents(split):
        sides: list[tuple[Passage, ...]] = []
        places: list[dict[int, int]] = []
        for version, items in ((1, document.old), (2, document.new)):
            data = pdf_path(layout, document, version).read_bytes()
            started = time.perf_counter()
            passages = read_passages(parse_requirements(data, "pdf"), data, "pdf")
            seconds.append(time.perf_counter() - started)
            here = match(items, [_texts(passage) for passage in passages])
            wanted += len(items)
            found += len(here)
            first = min(here.values(), default=0)
            extra += len(passages) - first - len(here)
            lost += [
                f"{document.name} {version}: {items[x].plain}"
                for x in range(len(items))
                if x not in here
            ]
            lost += [
                f"{document.name} {version} read: {passages[x].item.source_text}"
                for x in range(first, len(passages))
                if x not in here.values()
            ]
            sides.append(passages)
            places.append(here)
        if all(
            len(here) == len(x)
            for here, x in zip(places, (document.old, document.new), strict=True)
        ):
            fronts = min(places[0].values()), min(places[1].values())
            cases.append(Case(document, sides[0], sides[1], places[0], places[1], fronts))
    result: dict[str, object] = {
        "passages read exactly": f"{found} of {wanted}",
        "passages that are not in the source": extra,
        "documents where both versions were read exactly": f"{len(cases)} of "
        f"{len(load_documents(split))}",
        "wanted": wanted,
        "found": found,
        "seconds for one file": round(sorted(seconds)[len(seconds) // 2], 2),
        "lost": lost,
    }
    if cases:
        result["comparison of those"] = measure(cases, by_specdiff)
        same = [_word_case(case.document) for case in cases]
        result["the same with the Word files"] = measure(same, by_specdiff)
    return result


def _word_case(document: Document) -> Case:
    old, new = read_file(document, 1), read_file(document, 2)
    places = find_places(document.old, old), find_places(document.new, new)
    return Case(document, old, new, *places, (places[0][0], places[1][0]))


def main() -> None:
    parser = argparse.ArgumentParser(description="See the first lines of this file.")
    parser.add_argument("split", choices=SPLITS)
    parser.add_argument("--details", action="store_true")
    options = parser.parse_args()
    results = {layout: run(options.split, layout) for layout in LAYOUTS}
    record = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "split": options.split,
        "pdf_version": PDF_VERSION,
        "revision": git("rev-parse", "HEAD"),
        "uncommitted_changes": bool(git("status", "--porcelain")),
        "sha256": {
            f"{layout}/{path.name}": sha256(path.read_bytes()).hexdigest()
            for layout in LAYOUTS
            for document in load_documents(options.split)
            for version in (1, 2)
            for path in [pdf_path(layout, document, version)]
        },
        "results": results,
    }
    (EVALS / "runs").mkdir(exist_ok=True)
    path = EVALS / "runs" / f"pdf-{options.split}.json"
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"found by reading line by line, in all layouts: {by_lines(options.split)}")
    for layout, result in results.items():
        print(f"\n{layout}")
        for name, value in result.items():
            if isinstance(value, dict):
                print(f"  {name}:")
                for inner, number in value.items():
                    if inner != "mistakes":
                        print(f"    {inner}: {number}")
            elif name in ("wanted", "found"):
                continue
            elif name != "lost":
                print(f"  {name}: {value}")
            elif options.details:
                for text in result["lost"]:  # type: ignore[attr-defined]
                    print(f"    {text}")


if __name__ == "__main__":
    main()
