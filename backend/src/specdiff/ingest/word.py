"""Read the text of a Word file (.docx) as numbered lines, with its headings, lists and tables.

Every paragraph starts a new line, and so does a line break inside one. A table row is one line with
tabs between its cells, unless a cell holds more than one paragraph. Footnotes and text boxes follow
the paragraph that they belong to. No text is added or corrected. Headers,
footers, comments, automatic numbers and link addresses are left out.

The file is untrusted. It is only read: nothing in it is run, and no address in it is opened.
"""

import io
import posixpath
import re
import zipfile
import zlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from xml.etree.ElementTree import Element, TreeBuilder
from xml.parsers import expat

from markdown_it.token import Token

from specdiff.ingest.formats import (
    MAX_TEXT_BYTES,
    DocumentTooLargeError,
    InvalidWordFileError,
    IssueKind,
)

# Store with every parsed Word file. Change it whenever the same bytes could give a different text.
WORD_VERSION = "word-v1"
MAX_XML_BYTES = 20_000_000  # All parts of one file together, after unpacking.
MAX_ELEMENTS = 500_000  # Also all parts together. A few hundred full pages have fewer.
MAX_DEPTH = 200  # Real files stay far below. It also keeps the recursion here within its limits.

_NOT_WORD = "This is not a Word file, or it is damaged."
_OLD_OR_LOCKED = (
    "This is an old Word file, or it has a password. In Word, save it as .docx without a password."
)
_TOO_LARGE = "The Word file is too large once it is unpacked."
_TOO_MUCH_TEXT = f"The Word file holds more than {MAX_TEXT_BYTES // 1000} KB of text."
_OLE_FILE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

# Short names for namespaces. A dot, because ElementTree gives a colon in a path its own meaning.
_PREFIXES = {
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main": "w.",
    "http://purl.oclc.org/ooxml/wordprocessingml/main": "w.",
    "http://schemas.openxmlformats.org/officeDocument/2006/math": "m.",
    "http://purl.oclc.org/ooxml/officeDocument/math": "m.",
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships": "r.",
    "http://purl.oclc.org/ooxml/officeDocument/relationships": "r.",
    "http://schemas.openxmlformats.org/markup-compatibility/2006": "mc.",
    "http://www.w3.org/XML/1998/namespace": "xml.",
}
# Deleted or moved away by a tracked change that nobody has accepted or rejected yet.
_REMOVED = {"w.del", "w.moveFrom"}
_INSERTED = {"w.ins", "w.moveTo"}
_PROPERTIES = {"w.pPr", "w.rPr", "w.sdtPr", "w.tblPr", "w.tblGrid", "w.trPr", "w.tcPr", "w.rt"}
_SHAPES = {"w.drawing", "w.pict", "w.object"}
_PICTURES = {"blip", "imagedata", "chart", "relIds", "OLEObject", "contentPart"}
_UNREAD = {"w.sym", "m.oMath", "m.oMathPara", "w.altChunk", "w.subDoc"}
_HEADING = re.compile(r"heading ([1-9])", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class WordText:
    source: str
    tokens: tuple[Token, ...]  # As markdown-it would give them, so that one parser reads all files.
    issues: tuple[tuple[IssueKind, int], ...]  # With a 1-based line.


def read_word(data: bytes) -> WordText:
    if data.startswith(_OLE_FILE):
        raise InvalidWordFileError(_OLD_OR_LOCKED)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return _Reader(_Package(archive)).read()
    except (
        zipfile.BadZipFile,
        zlib.error,
        expat.ExpatError,
        EOFError,
        NotImplementedError,  # Packed in a way that Word does not use.
        RuntimeError,  # A part has a password.
        UnicodeError,
        OSError,
    ) as error:
        raise InvalidWordFileError(_NOT_WORD) from error


class _Package:
    """The parts of the file that hold text, found through the links between them."""

    def __init__(self, archive: zipfile.ZipFile) -> None:
        self.archive = archive
        self.budget = MAX_XML_BYTES
        self.elements = 0
        main = self._links("").get("officeDocument")
        document = self._part(main)
        if document is None:
            raise InvalidWordFileError(_NOT_WORD)
        body = document.find("w.body")
        if document.tag != "w.document" or body is None:
            raise InvalidWordFileError(_NOT_WORD)
        self.body = body
        links = self._links(main or "")
        self.styles = self._entries(links.get("styles"))
        self.notes = {
            (kind, note.get("w.id")): note
            for kind in ("footnote", "endnote")
            for note in self._entries(links.get(f"{kind}s"))
        }

    def _links(self, part: str) -> dict[str, str]:
        """The parts that this part names, by the kind of link."""
        folder, name = posixpath.split(part)
        found: dict[str, str] = {}
        for link in self._entries(posixpath.join(folder, "_rels", f"{name}.rels")):
            if link.get("TargetMode") != "External":
                target = posixpath.join("/", folder, link.get("Target", ""))
                kind = link.get("Type", "").rpartition("/")[2]
                found.setdefault(kind, posixpath.normpath(target).lstrip("/"))
        return found

    def _entries(self, name: str | None) -> list[Element]:
        part = self._part(name)
        return [] if part is None else list(part)

    def _part(self, name: str | None) -> Element | None:
        entries = [item for item in self.archive.infolist() if item.filename == name]
        if not entries:
            return None
        if len(entries) > 1:  # Programs would disagree about which one counts.
            raise InvalidWordFileError(_NOT_WORD)
        with self.archive.open(entries[0]) as file:
            xml = file.read(self.budget + 1)  # The size that the file claims can be a lie.
        self.budget -= len(xml)
        if self.budget < 0:
            raise DocumentTooLargeError(_TOO_LARGE)
        root, self.elements = _parse(xml, self.elements)
        return root


def _parse(xml: bytes, count: int) -> tuple[Element, int]:
    """Return the parsed part, and `count` with its elements added."""
    parser = expat.ParserCreate(namespace_separator=" ")
    parser.buffer_text = True
    builder = TreeBuilder()
    names: dict[str, str] = {}
    depth = 0

    def short(name: str) -> str:
        known = names.get(name)
        if known is None:
            space, _, local = name.rpartition(" ")
            known = names[name] = _PREFIXES.get(space, "") + local
        return known

    def start(name: str, attributes: dict[str, str]) -> None:
        nonlocal depth, count
        depth += 1
        count += 1
        if depth > MAX_DEPTH:
            raise InvalidWordFileError(_NOT_WORD)
        if count > MAX_ELEMENTS:
            raise DocumentTooLargeError(_TOO_LARGE)
        builder.start(short(name), {short(key): value for key, value in attributes.items()})

    def end(name: str) -> None:
        nonlocal depth
        depth -= 1
        builder.end(short(name))

    def refuse(*_: object) -> None:  # Word never writes one. They can name files or grow huge.
        raise InvalidWordFileError(_NOT_WORD)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = builder.data
    parser.StartDoctypeDeclHandler = refuse
    parser.Parse(xml, True)
    root = builder.close()
    assert isinstance(root, Element)  # noqa: S101 - Expat refuses a document without one.
    return root, count


@dataclass(slots=True)
class _Paragraph:
    text: str = ""
    level: int | None = None  # Of a heading. The title of the document is 0.
    list_level: int | None = None
    problems: list[IssueKind] = field(default_factory=list)
    attached: list[Element] = field(default_factory=list)  # Footnotes and text boxes.


@dataclass(frozen=True, slots=True)
class _Style:
    level: int | None = None
    list_level: int | None = None
    is_contents: bool = False


@dataclass(slots=True)
class _Table:
    rows: list[list[list["_Paragraph | _Table"]]]  # Rows of cells.
    has_header: bool


class _Reader:
    def __init__(self, package: _Package) -> None:
        self.package = package
        self.lines: list[str] = []
        self.size = -1  # Of the text in bytes. The last line has no line break after it.
        self.tokens: list[Token] = []
        self.issues: list[tuple[IssueKind, int]] = []
        self.used_notes: set[tuple[str, str | None]] = set()
        self.styles = _read_styles(package.styles)

    def read(self) -> WordText:
        self._write(self._blocks(self.package.body))
        return WordText(
            "\n".join(self.lines), tuple(self.tokens), tuple(dict.fromkeys(self.issues))
        )

    # Reading: from the file to paragraphs and tables.

    def _blocks(self, container: Element) -> Iterator[_Paragraph | _Table]:
        for node in _children(container):
            if node.tag == "w.p":
                paragraph = self._paragraph(node)
                if paragraph is not None:
                    yield paragraph
            elif node.tag == "w.tbl":
                yield self._table(node)
            elif node.tag in _REMOVED:
                yield _Paragraph(problems=["tracked_changes"])
            elif node.tag in _INSERTED:
                yield _Paragraph(problems=["tracked_changes"])
                yield from self._blocks(node)
            elif node.tag in _UNREAD:
                yield _Paragraph(problems=["unread_content"])
            elif node.tag == "w.sdt" and _is_contents(node):
                continue
            elif node.tag not in _PROPERTIES:
                yield from self._blocks(node)

    def _paragraph(self, node: Element) -> _Paragraph | None:
        properties = node.find("w.pPr")
        style = self.styles.get(_value(properties, "w.pStyle") or "", _Style())
        if style.is_contents:
            return None  # A generated table of contents only repeats the headings.
        found = _Paragraph(level=style.level, list_level=style.list_level)
        if (outline := _number(properties, "w.outlineLvl")) is not None:
            found.level = outline + 1 if outline < 9 else None
        if properties is not None and (numbering := properties.find("w.numPr")) is not None:
            is_list = _value(numbering, "w.numId") != "0"
            found.list_level = (_number(numbering, "w.ilvl") or 0) if is_list else None
        if properties is not None and any(
            mark.tag in _REMOVED | _INSERTED for mark in properties.iterfind("w.rPr/*")
        ):
            found.problems.append("tracked_changes")  # Two paragraphs were joined or split.
        parts: list[str] = []
        self._collect(node, parts, found)
        found.text = "".join(parts).strip("\n")
        return found

    def _collect(self, node: Element, parts: list[str], found: _Paragraph) -> None:
        for child in _children(node):
            match child.tag:
                case "w.t":
                    text = re.sub(r"[\t\r\n]", " ", child.text or "")
                    parts.append(text if child.get("xml.space") == "preserve" else text.strip(" "))
                case "w.tab" | "w.ptab":
                    parts.append("\t")
                case "w.br" | "w.cr":
                    parts.append("\n")
                case "w.noBreakHyphen":
                    parts.append("\u2011")
                case "w.footnoteReference" | "w.endnoteReference":
                    key = (child.tag[2:].removesuffix("Reference"), child.get("w.id"))
                    note = self.package.notes.get(key)
                    if note is None:
                        found.problems.append("unread_content")
                    elif key not in self.used_notes:  # Once, or a file could repeat one endlessly.
                        self.used_notes.add(key)
                        found.attached.append(note)
                case tag if tag in _REMOVED:
                    found.problems.append("tracked_changes")
                case tag if tag in _SHAPES:
                    self._shape(child, found)
                case tag if tag in _UNREAD:
                    found.problems.append("unread_content")
                case tag if tag in _PROPERTIES:
                    pass
                case tag:
                    if tag in _INSERTED:
                        found.problems.append("tracked_changes")
                    properties = child.find("w.rPr") if tag == "w.r" else None
                    if _is_on(properties, "w.vanish"):
                        if any(True for _ in child.iter("w.t")):
                            found.problems.append("hidden_text")
                        continue
                    if _is_on(properties, "w.strike") or _is_on(properties, "w.dstrike"):
                        found.problems.append("struck_text")
                    self._collect(child, parts, found)

    def _shape(self, node: Element, found: _Paragraph) -> None:
        for child in _children(node):
            if child.tag == "w.txbxContent":
                found.attached.append(child)
                continue
            if child.tag in _PICTURES:
                found.problems.append("unread_content")
            self._shape(child, found)

    def _table(self, node: Element) -> _Table:
        rows: list[list[list[_Paragraph | _Table]]] = []
        removed = _Paragraph(problems=["tracked_changes"])
        for row in _inside(node, "w.tr"):
            if row.find("w.trPr/w.del") is not None:
                rows.append([[removed]])
                continue
            cells = [list(self._blocks(cell)) for cell in _inside(row, "w.tc")]
            if row.find("w.trPr/w.ins") is not None and cells:
                cells[0].insert(0, removed)
            rows.append(cells)
        first = next(_inside(node, "w.tr"), None)
        has_header = first is not None and _is_on(first.find("w.trPr"), "w.tblHeader")
        return _Table(rows, has_header)

    # Writing: from paragraphs and tables to lines, and to the tokens that describe them.

    def _write(self, blocks: Iterable[_Paragraph | _Table]) -> None:
        lists: list[tuple[int, Callable[[], None], Callable[[], None]]] = []

        def close(level: int) -> None:
            while lists and lists[-1][0] >= level:
                _, end_list, end_item = lists.pop()
                end_item()
                end_list()

        for block in blocks:
            if isinstance(block, _Table):
                close(0)
                self._write_table(block)
                continue
            level = block.list_level if block.level is None else None
            if not block.text.strip():
                self._write_paragraph(block)
            elif level is None:
                close(0)
                self._write_paragraph(block)
            else:
                close(level + 1)
                if lists and lists[-1][0] == level:
                    _, end_list, end_item = lists.pop()
                    end_item()
                else:
                    end_list = self._open("bullet_list")
                lists.append((level, end_list, self._open("list_item")))
                self._write_paragraph(block)
        close(0)

    def _write_paragraph(self, paragraph: _Paragraph) -> None:
        line = len(self.lines) + 1
        self.issues += [(problem, line) for problem in paragraph.problems]
        if paragraph.level is None:
            self._write_text("paragraph", "p", [paragraph.text])
        else:
            self._write_text("heading", f"h{paragraph.level}", [paragraph.text])
        self._write_attached(paragraph)

    def _write_attached(self, paragraph: _Paragraph) -> None:
        for element in paragraph.attached:
            self._write(self._blocks(element))

    def _write_text(self, kind: str, tag: str, cells: list[str]) -> None:
        """Add the lines of one paragraph, heading or row, and its tokens if it is not empty."""
        text = "\t".join(cells).rstrip("\t")
        end = self._open(kind, tag)
        self.lines += text.split("\n")
        self.size += len(text.encode()) + 1
        if self.size > MAX_TEXT_BYTES:
            raise DocumentTooLargeError(_TOO_MUCH_TEXT)
        if not text.strip():
            self.tokens.pop()
            return
        for cell in cells:
            end_cell = self._open("td") if kind == "tr" else None
            content = "\n".join(part.strip() for part in cell.split("\n"))
            self.tokens.append(Token("inline", "", 0, content=content, children=[]))
            if end_cell:
                end_cell()
        end()

    def _write_table(self, table: _Table) -> None:
        if all(len(row) <= 1 for row in table.rows):  # Only a frame around ordinary text.
            self._write(block for row in table.rows for cell in row for block in cell)
            return
        end_table = self._open("table")
        for number, row in enumerate(table.rows):
            is_header = number == 0 and table.has_header
            end_part = self._open("thead" if is_header else "tbody")
            self._write_row(row)
            end_part()
        end_table()

    def _write_row(self, row: list[list[_Paragraph | _Table]]) -> None:
        cells = [
            [block for block in cell if isinstance(block, _Table) or block.text.strip()]
            for cell in row
        ]
        texts = [cell[0].text if cell and isinstance(cell[0], _Paragraph) else "" for cell in cells]
        everything = [block for cell in row for block in cell]
        if all(len(cell) <= 1 and not isinstance((*cell, None)[0], _Table) for cell in cells):
            line = len(self.lines) + 1
            paragraphs = [block for block in everything if isinstance(block, _Paragraph)]
            self.issues += [(problem, line) for item in paragraphs for problem in item.problems]
            self._write_text("tr", "tr", texts)
            for item in paragraphs:
                self._write_attached(item)
        elif len(cells) > 1 and len(cells[0]) == 1 and texts[0]:
            # What the first cell names, such as a requirement, continues in the other cells.
            end = self._open("list_item")
            self._write(everything)
            end()
        else:
            self._write(everything)

    def _open(self, kind: str, tag: str = "") -> Callable[[], None]:
        """Add an opening token now, and return what adds the closing one."""
        opening = Token(f"{kind}_open", tag, 1, map=[len(self.lines), len(self.lines)])
        self.tokens.append(opening)

        def end() -> None:
            opening.map = [(opening.map or [0])[0], len(self.lines)]
            self.tokens.append(Token(f"{kind}_close", tag, -1))

        return end


def _children(node: Element) -> Iterator[Element]:
    """The children, with only one of several ways to draw the same thing."""
    for child in node:
        if child.tag == "mc.AlternateContent":
            choice = child.find("mc.Choice")
            if choice is None:
                choice = child.find("mc.Fallback")
            if choice is not None:
                yield from _children(choice)
        else:
            yield child


def _inside(node: Element, tag: str) -> Iterator[Element]:
    """Rows of a table or cells of a row, which can have wrappers around them."""
    for child in _children(node):
        if child.tag == tag:
            yield child
        elif child.tag not in _PROPERTIES | _REMOVED:
            yield from _inside(child, tag)


def _read_styles(entries: Iterable[Element]) -> dict[str, _Style]:
    nodes = {
        node.get("w.styleId", ""): node
        for node in entries
        if node.tag == "w.style" and node.get("w.type") == "paragraph"
    }
    found: dict[str, _Style] = {}
    for name, node in nodes.items():
        if node.get("w.default") in ("1", "true", "on"):
            found[""] = _read_style(name, nodes)  # Paragraphs that name no style have this one.
        found[name] = _read_style(name, nodes)
    return found


def _read_style(style: str, nodes: dict[str, Element]) -> _Style:
    """A style takes what it does not say itself from the style that it is based on."""
    level: int | None = None
    list_level: int | None = None
    has_level = has_list = False
    is_contents = (_value(nodes[style], "w.name") or "").lower().startswith("toc ")
    for _ in range(20):  # More than Word allows, and an end for styles that name each other.
        node = nodes.get(style)
        if node is None:
            break
        name = _value(node, "w.name") or ""
        properties = node.find("w.pPr")
        if not has_level:
            outline = _number(properties, "w.outlineLvl")
            if outline is not None:
                level, has_level = (outline + 1 if outline < 9 else None), True
            elif heading := _HEADING.fullmatch(name):
                level, has_level = int(heading[1]), True
            elif name.lower() == "title":
                level, has_level = 0, True
        if not has_list and properties is not None:
            numbering = properties.find("w.numPr")
            if numbering is not None:
                has_list = True
                if _value(numbering, "w.numId") != "0":
                    list_level = _number(numbering, "w.ilvl") or 0
        style = _value(node, "w.basedOn") or ""
    return _Style(level, list_level, is_contents)


def _is_contents(control: Element) -> bool:
    gallery = control.find("w.sdtPr/w.docPartObj/w.docPartGallery")
    return gallery is not None and gallery.get("w.val") == "Table of Contents"


def _value(node: Element | None, name: str) -> str | None:
    found = node.find(name) if node is not None else None
    return found.get("w.val") if found is not None else None


def _number(node: Element | None, name: str) -> int | None:
    value = _value(node, name) or ""
    return min(int(value), 9) if re.fullmatch(r"[0-9]{1,4}", value) else None


def _is_on(node: Element | None, name: str) -> bool:
    found = node.find(name) if node is not None else None
    return found is not None and found.get("w.val", "1") not in ("0", "false", "off")
