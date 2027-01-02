"""Write the synthetic company documents as web pages, which a browser can print to PDF files.

They hold the same words as the Word files in two other layouts: `book` has justified text with
wide gaps, and tables without lines between their columns. `columns` has two columns of text.

Usage: uv run --project backend python evals/company_pages.py FOLDER [BROWSER [SPLIT]]
With the path of Chrome or Edge, this also prints them. The files in `evals/company/pdf/` were made
this way, except those in `word/`, which come from `evals/company/make.ps1 ... -Pdf`.
"""

import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path

from company_documents import SPLITS, Document, Item, file_name, load_documents

LAYOUTS = ("book", "columns")
_COMMON = """
@page { size: A4; margin: 24mm 20mm;
  @top-left { content: "%(code)s  %(title)s, version %(number)s"; font: 8pt sans-serif }
  @bottom-right { content: "Page " counter(page) " of " counter(pages); font: 8pt sans-serif }
  @bottom-left { content: "SYNTHETIC, for testing"; font: 8pt sans-serif } }
h1 { font-size: 22pt } h2 { break-after: avoid }
section.front { break-after: page } td, th { text-align: left; vertical-align: top }
"""
STYLES = {
    "book": """
body { font: 10.5pt/1.4 Georgia, serif; text-align: justify }
p { margin: 0 0 6pt } h2 { font-size: 13pt; margin: 16pt 0 5pt }
p.clause { padding-left: 34pt; text-indent: -34pt }
p.clause b { display: inline-block; width: 34pt; text-indent: 0; font-weight: normal }
table { border-collapse: collapse; width: 100%; margin: 6pt 0 12pt }
td, th { padding: 4pt 20pt 4pt 0; border-bottom: .5pt solid #888; width: 30% }
""",
    "columns": """
body { font: 9.5pt/1.3 Arial, sans-serif } p { margin: 0 0 5pt }
section.body { column-count: 2; column-gap: 9mm; column-fill: auto }
h2 { font-size: 9.5pt; text-transform: uppercase; margin: 12pt 0 4pt }
p.clause b { font-weight: normal; margin-right: 5pt }
table { border-collapse: collapse; width: 100%; margin: 4pt 0 10pt }
td, th { padding: 3pt 5pt; border: .5pt solid #444 }
""",
}


def _table(rows: list[tuple[bool, list[str]]]) -> str:
    html = ""
    for is_head, cells in rows:
        tag = "th" if is_head else "td"
        html += "<tr>" + "".join(f"<{tag}>{escape(x)}</{tag}>" for x in cells) + "</tr>"
    return f"<table>{html}</table>"


def _body(items: list[Item], numbers: str) -> str:
    html, section, clause = "", 0, 0
    rows: list[tuple[bool, list[str]]] = []
    for item in [*items, None]:
        if rows and (item is None or not item.mark.startswith("|")):
            html += _table(rows)
            rows = []
        if item is None:
            break
        text = escape(item.text, quote=False)
        if item.mark.startswith("|"):
            rows.append((item.mark == "|!", item.text.split(" | ")))
        elif item.mark == "#":
            section, clause = section + 1, clause if numbers == "RET" else 0
            html += f"<h2>{f'{section}. ' if numbers in ('auto', 'typed') else ''}{text}</h2>"
        elif item.mark == "." and numbers != "none":
            clause += 1
            shown = f"RET-{clause:02}" if numbers == "RET" else f"{section}.{clause}"
            html += f'<p class="clause"><b>{shown}</b> {text}</p>'
        else:
            html += f"<p>{text}</p>"
    return html


def write_page(document: Document, version: int, layout: str) -> str:
    facts = document.facts
    history = [facts[f"v{x}"].split(" | ") for x in range(version, 0, -1)]
    values = {"code": facts["code"], "title": facts["title"], "number": history[0][0]}
    control = [
        ["Document number", facts["code"]],
        ["Version", history[0][0]],
        ["Effective date", history[0][1]],
        ["Owner", facts["owner"]],
        ["Approved by", facts["approver"]],
    ]
    front = (
        f"<p>{escape(document.company)}</p><h1>{escape(facts['title'])}</h1><p><i>{document.notice}</i></p>"
        + _table([(False, row) for row in control])
        + "<h2>Revision history</h2>"
        + _table([(True, ["Version", "Date", "Changes"]), *((False, row) for row in history)])
    )
    body = _body(document.old if version == 1 else document.new, facts["numbers"])
    return (
        '<!doctype html><html lang="en-GB"><meta charset="utf-8"><title></title>'
        f"<style>{_COMMON % values}{STYLES[layout]}</style>"
        f'<section class="front">{front}</section><section class="body">{body}</section></html>'
    )


def main() -> None:
    folder = Path(sys.argv[1])
    browser = sys.argv[2] if len(sys.argv) > 2 else None
    chosen = sys.argv[3:] or SPLITS
    for layout in LAYOUTS:
        (folder / layout).mkdir(parents=True, exist_ok=True)
        for document in [x for split in chosen for x in load_documents(split)]:
            for version in (1, 2):
                name = file_name(document, version)
                path = (folder / layout / name).with_suffix(".html")
                path.write_text(write_page(document, version, layout), encoding="utf-8")
                if browser:
                    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
                        subprocess.run(  # noqa: S603 - The browser that the user named.
                            [
                                browser,
                                "--headless",
                                "--disable-gpu",
                                "--no-first-run",
                                f"--user-data-dir={profile}",
                                f"--print-to-pdf={path.with_suffix('.pdf').resolve()}",
                                path.resolve().as_uri(),
                            ],
                            check=True,
                            capture_output=True,
                            timeout=60,
                        )
                    path.unlink()


if __name__ == "__main__":
    main()
