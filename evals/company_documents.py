"""Read the sources of the synthetic company documents, and write them as Word files.

A source in `evals/company/` holds both versions of one document and says what each change does. The
marks are never in the Word files. Version 1 is the text itself, and these lines make version 2:

    # Heading   . numbered clause   p paragraph   | row of a table   |! its first row
    . #name Text                    a clause that is used again below
      => material: New text         the meaning changes
      => harmless: New text         only the words change
      => split harmless: A || B     the same rule in two clauses
      => removed      => moved      the clause is gone here
    + . Text                        only in version 2
    + . @name [material: New text]  the clause from above, now here

Usage: uv run --project backend python evals/company_documents.py FOLDER [dev|heldout|heldout-2]
This writes the files as plain Word XML. `company/make.ps1` lets Word itself save them again.
"""

import re
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from xml.sax.saxutils import escape

FOLDER = Path(__file__).resolve().parent / "company"
COMPANY = "Larkmoor Medical Supply Ltd."
SPLITS = ("dev", "heldout", "heldout-2")
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006"
OFFICE = "application/vnd.openxmlformats-officedocument.wordprocessingml"

Effect = Literal["same", "material", "harmless", "added", "removed"]


@dataclass(frozen=True)
class Item:
    """One paragraph or row of one version. `mark` says what it is: `#`, `.`, `p`, `|` or `|!`."""

    mark: str
    text: str

    @property
    def plain(self) -> str:
        return " ".join(self.text.replace(" | ", " ").split())


@dataclass(frozen=True)
class Link:
    """What happened to one passage. The numbers are places in the two versions."""

    old: tuple[int, ...]
    new: tuple[int, ...]
    effect: Effect


@dataclass
class Document:
    name: str
    facts: dict[str, str]
    old: list[Item] = field(default_factory=list)
    new: list[Item] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)

    @property
    def company(self) -> str:
        return self.facts.get("company", COMPANY)

    @property
    def notice(self) -> str:
        name = self.company.removesuffix(" Ltd.")
        return (
            f"Synthetic document. {name} and everyone named here are made up, and this "
            "text was written only to test SpecDiff."
        )


_FACT = re.compile(r"(\w+): (.+)")
_ITEM = re.compile(r"(?P<added>\+ )?(?P<mark>#|\.|p|\|!|\|) (?P<text>.+)")
_EDIT = re.compile(r"  => (?:(removed|moved)|(split )?(material|harmless): (.+))")
_AGAIN = re.compile(r"@(\w+)(?: (material|harmless): (.+))?")
_NAME = re.compile(r"#(\w+) ")
_ROW = re.compile(r"^\|!? ")


def read_source(path: Path) -> Document:
    lines = path.read_text(encoding="utf-8").splitlines()
    start = lines.index("")
    found = [match for line in lines[:start] if (match := _FACT.fullmatch(line))]
    facts = {match[1]: match[2] for match in found}
    document = Document(path.stem, facts)
    moved: dict[str, tuple[int, Item]] = {}
    body = [line for line in lines[start:] if line]
    for number, line in enumerate(body):
        if line.startswith("  "):
            continue  # It was read together with the line before it.
        match = _ITEM.fullmatch(line)
        if match is None:
            raise ValueError(f"{path.name}: cannot read {line!r}")
        mark, text = match["mark"], match["text"]
        if match["added"]:
            again = _AGAIN.fullmatch(text)
            old: tuple[int, ...] = ()
            effect: Effect = "added"
            if again:
                place, item = moved.pop(again[1])
                old, text = (place,), again[3] or item.text
                effect = "material" if again[2] == "material" else "harmless"
            document.new.append(Item(mark, text))
            document.links.append(Link(old, (len(document.new) - 1,), effect))
            continue
        name = _NAME.match(text)
        item = Item(mark, text[name.end() :] if name else text)
        document.old.append(item)
        here = (len(document.old) - 1,)
        after = body[number + 1] if number + 1 < len(body) else ""
        edit = _EDIT.fullmatch(after)
        if after.startswith("  ") and edit is None:
            raise ValueError(f"{path.name}: cannot read {after!r}")
        if edit is None:
            texts, effect = [item.text], "same"
        elif edit[1] == "removed":
            texts, effect = [], "removed"
        elif edit[1] == "moved":
            if name is None:
                raise ValueError(f"{path.name}: what is moved needs a name: {line!r}")
            moved[name[1]] = here[0], item
            continue
        else:
            texts = edit[4].split(" || ") if edit[2] else [edit[4]]
            effect = "material" if edit[3] == "material" else "harmless"
        first = len(document.new)
        document.new += [Item(mark, _ROW.sub("", x)) for x in texts]
        document.links.append(Link(here, tuple(range(first, len(document.new))), effect))
    if moved:
        raise ValueError(f"{path.name}: never used again: {', '.join(moved)}")
    return document


def load_documents(split: str) -> list[Document]:
    return [read_source(path) for path in sorted((FOLDER / split).glob("*.txt"))]


def file_name(document: Document, version: int) -> str:
    return f"{document.name}-v{document.facts[f'v{version}'].split(' | ')[0]}.docx"


# From here on, only what a Word file needs.


def _run(text: str, properties: str = "") -> str:
    parts = "<w:tab/>".join(
        f'<w:t xml:space="preserve">{escape(part)}</w:t>' if part else ""
        for part in text.split("\t")
    )
    return f"<w:r><w:rPr>{properties}</w:rPr>{parts}</w:r>"


def _field(code: str, shown: str = "1") -> str:
    kinds = ("begin", "separate", "end")
    begin, middle, end = (f'<w:r><w:fldChar w:fldCharType="{kind}"/></w:r>' for kind in kinds)
    order = f'<w:r><w:instrText xml:space="preserve"> {code} </w:instrText></w:r>'
    return f"{begin}{order}{middle}{_run(shown)}{end}"


def _p(content: str, style: str = "") -> str:
    named = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{named}{content if content.startswith('<') else _run(content)}</w:p>"


def _table(rows: list[tuple[bool, list[str]]]) -> str:
    """Each row says whether it is the first one, with names for the columns."""
    columns = max(len(cells) for _, cells in rows)
    width = 9360 // columns
    xml = ""
    for is_head, cells in rows:
        mark = "<w:trPr><w:cantSplit/><w:tblHeader/></w:trPr>" if is_head else ""
        shade = '<w:shd w:val="clear" w:color="auto" w:fill="1F4E5F"/>' if is_head else ""
        style = "TableHead" if is_head else "TableText"
        xml += f"<w:tr>{mark}" + "".join(
            f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{shade}</w:tcPr>'
            f"{_p(x, style)}</w:tc>"
            for x in cells
        )
        xml += "</w:tr>"
    grid = f'<w:gridCol w:w="{width}"/>' * columns
    return (
        '<w:tbl><w:tblPr><w:tblStyle w:val="Lines"/><w:tblW w:w="9360" w:type="dxa"/></w:tblPr>'
        f"<w:tblGrid>{grid}</w:tblGrid>{xml}</w:tbl>"
    )


def _front(document: Document, version: int) -> str:
    facts = document.facts
    history = [facts[f"v{number}"].split(" | ") for number in range(version, 0, -1)]
    number, date, _ = history[0]
    control = [
        ["Document number", facts["code"]],
        ["Version", number],
        ["Effective date", date],
        ["Owner", facts["owner"]],
        ["Approved by", facts["approver"]],
        ["Classification", "Internal"],
    ]
    return "".join(
        [
            _p(document.company, "Company"),
            _p(facts["title"], "Title"),
            _p(document.notice, "Notice"),
            _table([(False, row) for row in control]),
            _p("Revision history", "FrontHeading"),
            _table([(True, ["Version", "Date", "Changes"]), *((False, row) for row in history)]),
            _p("Contents", "FrontHeading"),
            _p(_field('TOC \\o "1-1" \\h \\z \\u', "Contents"), "TOC1"),
            _p('<w:r><w:br w:type="page"/></w:r>'),
        ]
    )


def _body(items: list[Item], numbers: str) -> str:
    xml, section, clause = "", 0, 0
    rows: list[tuple[bool, list[str]]] = []
    for item in [*items, None]:
        if rows and (item is None or not item.mark.startswith("|")):
            xml += _table(rows) + _p("", "AfterTable")
            rows = []
        if item is None:
            break
        if item.mark.startswith("|"):
            rows.append((item.mark == "|!", item.text.split(" | ")))
        elif item.mark == "#":
            section, clause = section + 1, clause if numbers == "RET" else 0
            typed = f"{section}.\t" if numbers == "typed" else ""
            xml += _p(typed + item.text, "Heading1" if numbers == "auto" else "PlainHeading")
        elif item.mark == "." and numbers != "none":
            clause += 1
            shown = {"typed": f"{section}.{clause}\t", "RET": f"RET-{clause:02}\t"}.get(numbers, "")
            xml += _p(shown + item.text, "Clause" if numbers == "auto" else "TypedClause")
        else:
            xml += _p(item.text)
    return xml


def _style(name: str, title: str, paragraph: str = "", run: str = "", based: str = "Normal") -> str:
    return (
        f'<w:style w:type="paragraph" w:styleId="{name}"><w:name w:val="{title}"/>'
        f'<w:basedOn w:val="{based}"/><w:qFormat/>'
        f"<w:pPr>{paragraph}</w:pPr><w:rPr>{run}</w:rPr></w:style>"
    )


_HEADING = '<w:keepNext/><w:spacing w:before="320" w:after="100"/><w:outlineLvl w:val="0"/>'
_HEADING_RUN = '<w:b/><w:color w:val="1F4E5F"/><w:sz w:val="28"/>'
_HANGING = '<w:spacing w:after="110"/><w:ind w:left="720" w:hanging="720"/>'
_LINES = "".join(
    f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="B7C4C9"/>'
    for side in ("top", "left", "bottom", "right", "insideH", "insideV")
)
_STYLES = (
    f'<w:styles xmlns:w="{W}"><w:docDefaults><w:rPrDefault><w:rPr>'
    '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/><w:sz w:val="22"/>'
    '<w:lang w:val="en-GB"/></w:rPr></w:rPrDefault></w:docDefaults>'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>'
    '<w:pPr><w:spacing w:after="120" w:line="264" w:lineRule="auto"/></w:pPr></w:style>'
    '<w:style w:type="table" w:styleId="Lines"><w:name w:val="Table Lines"/><w:tblPr><w:tblBorders>'
    f'{_LINES}</w:tblBorders><w:tblCellMar><w:left w:w="100" w:type="dxa"/>'
    '<w:right w:w="100" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style>'
    + _style("Title", "Title", '<w:spacing w:after="160"/>', '<w:b/><w:sz w:val="52"/>')
    + _style(
        "Company",
        "Company",
        '<w:spacing w:before="600" w:after="60"/>',
        '<w:caps/><w:color w:val="1F4E5F"/><w:spacing w:val="30"/>',
    )
    + _style(
        "Notice",
        "Notice",
        '<w:pBdr><w:left w:val="single" w:sz="24" w:space="8" w:color="C25B1F"/></w:pBdr>'
        '<w:spacing w:after="280"/>',
        '<w:i/><w:color w:val="7A3A12"/>',
    )
    + _style("FrontHeading", "Front Heading", '<w:spacing w:before="320"/>', _HEADING_RUN)
    + _style(
        "Heading1",
        "heading 1",
        '<w:keepNext/><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
        '<w:spacing w:before="320" w:after="100"/><w:outlineLvl w:val="0"/>',
        _HEADING_RUN,
    )
    + _style(
        "PlainHeading",
        "Plain Heading",
        '<w:numPr><w:numId w:val="0"/></w:numPr><w:tabs><w:tab w:val="left" w:pos="720"/></w:tabs>'
        '<w:ind w:left="0" w:firstLine="0"/>',
        based="Heading1",
    )
    + _style(
        "Clause",
        "Clause",
        '<w:numPr><w:ilvl w:val="1"/><w:numId w:val="1"/></w:numPr><w:spacing w:after="110"/>',
    )
    + _style("TypedClause", "Typed Clause", _HANGING)
    + _style("TableText", "Table Text", '<w:spacing w:before="50" w:after="50"/>')
    + _style("TableHead", "Table Head", "", '<w:b/><w:color w:val="FFFFFF"/>', "TableText")
    + _style("AfterTable", "After Table", '<w:spacing w:after="60"/>', '<w:sz w:val="12"/>')
    + _style("TOC1", "toc 1", '<w:tabs><w:tab w:val="right" w:leader="dot" w:pos="9360"/></w:tabs>')
    + _style("Header", "header", "", '<w:color w:val="5A6B72"/><w:sz w:val="17"/>')
    + "</w:styles>"
)
_LEVELS = "".join(
    f'<w:lvl w:ilvl="{level}"><w:start w:val="1"/><w:numFmt w:val="decimal"/>'
    f'<w:pStyle w:val="{style}"/><w:lvlText w:val="{text}"/><w:lvlJc w:val="left"/>'
    '<w:pPr><w:ind w:left="720" w:hanging="720"/></w:pPr></w:lvl>'
    for level, style, text in ((0, "Heading1", "%1"), (1, "Clause", "%1.%2"))
)
_NUMBERING = (
    f'<w:numbering xmlns:w="{W}"><w:abstractNum w:abstractNumId="0">'
    f'<w:multiLevelType w:val="multilevel"/>{_LEVELS}</w:abstractNum>'
    '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>'
)


def word_parts(document: Document, version: int) -> dict[str, str]:
    facts, items = document.facts, document.old if version == 1 else document.new
    number = facts[f"v{version}"].split(" | ")[0]
    head = f"{facts['code']}  {facts['title']}, version {number}\tSYNTHETIC, for testing"
    tabs = '<w:pPr><w:pStyle w:val="Header"/><w:tabs><w:tab w:val="right" w:pos="9360"/></w:tabs>'
    owner = _run(f"{document.company}\tPage ")
    footer = f"{owner}{_field('PAGE')}{_run(' of ')}{_field('NUMPAGES')}"
    parts = {"styles": _STYLES, "numbering": _NUMBERING}
    parts["header1"] = f'<w:hdr xmlns:w="{W}"><w:p>{tabs}</w:pPr>{_run(head)}</w:p></w:hdr>'
    parts["footer1"] = f'<w:ftr xmlns:w="{W}"><w:p>{tabs}</w:pPr>{footer}</w:p></w:ftr>'
    kinds = {name: name.rstrip("1") for name in parts}
    links = "".join(
        f'<Relationship Id="r{name}" Type="{R}/{kind}" Target="{name}.xml"/>'
        for name, kind in kinds.items()
    )
    types = "".join(
        f'<Override PartName="/word/{name}.xml" ContentType="{OFFICE}.{kind}+xml"/>'
        for name, kind in {**kinds, "document": "document.main"}.items()
    )
    section = (
        '<w:sectPr><w:headerReference w:type="default" r:id="rheader1"/>'
        '<w:footerReference w:type="default" r:id="rfooter1"/>'
        '<w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1273" w:bottom="1300"'
        ' w:left="1273" w:header="680" w:footer="600" w:gutter="0"/></w:sectPr>'
    )
    body = _front(document, version) + _body(items, facts["numbers"])
    parts["document"] = (
        f'<w:document xmlns:w="{W}" xmlns:r="{R}"><w:body>{body}{section}</w:body></w:document>'
    )
    return {
        "[Content_Types].xml": f'<Types xmlns="{P}/content-types"><Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        f'<Default Extension="xml" ContentType="application/xml"/>{types}</Types>',
        "_rels/.rels": f'<Relationships xmlns="{P}/relationships"><Relationship Id="r1" '
        f'Type="{R}/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/_rels/document.xml.rels": f'<Relationships xmlns="{P}/relationships">{links}'
        "</Relationships>",
        **{f"word/{name}.xml": text for name, text in parts.items()},
    }


def main() -> int:
    chosen = sys.argv[2:] or SPLITS
    if len(sys.argv) < 2 or not Path(sys.argv[1]).is_dir() or not set(chosen) <= set(SPLITS):
        print(__doc__)
        return 2
    for document in [x for split in chosen for x in load_documents(split)]:
        for version in (1, 2):
            path = Path(sys.argv[1]) / file_name(document, version)
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
                for name, text in word_parts(document, version).items():
                    archive.writestr(name, f'<?xml version="1.0" encoding="UTF-8"?>{text}')
            print(path.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
