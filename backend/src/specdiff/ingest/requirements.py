"""Find requirements in a Markdown, plain-text, Word or PDF document, with exact source spans.

Extraction favors recall: anything that carries a label (SEC-017) or an obligation word (shall, may)
becomes a requirement. Text that looks like a requirement but cannot be used is reported as an issue
instead of being dropped.

`find_other_text` returns everything else, so that a comparison covers the whole document.
"""

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Literal

from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode

from specdiff.ingest.blocks import SourceText
from specdiff.ingest.formats import (
    EmptyDocumentError,
    InvalidDocumentError,
    IssueKind,
    SourceFormat,
)
from specdiff.ingest.pdf import PDF_VERSION, read_pdf
from specdiff.ingest.word import WORD_VERSION, read_word

# Store with every parsed document. Change it whenever the same bytes could give a different result.
PARSER_VERSION = "requirements-v1"
_BLOCKS = ("heading", "paragraph", "tr", "fence", "code_block", "html_block")

_NEWLINE = re.compile(r"\r\n|\r|\n")
_FRONT_MATTER = re.compile(r"\A---[ \t]*\n[\w-]+:.*\n(?:.*\n)*?---[ \t]*(?=\n|\Z)")
_OBLIGATION = re.compile(
    r"\b(?:(?:must|shall|should)(?:n['\u2019]t)?|may(?!\s+\d)|required|recommended|optional)\b",
    re.IGNORECASE,
)
_LABEL = re.compile(
    r"""
    \[?
    (?P<label>[A-Z][A-Z0-9]{0,15}(?:[-_][A-Z0-9]{1,15}){0,4}?[-_]?\d{1,9}(?:\.\d{1,9}){0,5})
    (?![\w-])\]?
    (?:
        \s*[:.)\u2013\u2014-](?=\s|$)
        | (?=\s|$)(?!\s+[a-z])  # "SHA-256 shall be used" starts with a name, not a label.
    )
    \s*
    """,
    re.VERBOSE,
)
_SENTENCE_END = re.compile(r"[.;:!?]\W*$")
_WORD = re.compile(r"[^\W_]")


@dataclass(frozen=True, slots=True)
class Requirement:
    """One requirement. `label` is what the document calls it, never its identity.

    Offsets count Unicode characters in `read_source`, end exclusive, so
    `read_source(...)[char_start:char_end] == source_text`. Lines start at 1 and include both ends.
    `text` is for matching only: no markup or label, and whitespace collapsed.
    """

    label: str | None
    title: str | None
    heading_path: tuple[str, ...]
    source_text: str
    text: str
    char_start: int
    char_end: int
    line_start: int
    line_end: int


@dataclass(frozen=True, slots=True)
class Issue:
    """Something a person should know about, at a 1-based line."""

    kind: IssueKind
    line: int


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    requirements: tuple[Requirement, ...]
    issues: tuple[Issue, ...]


@dataclass(frozen=True, slots=True)
class OtherText:
    """Text that is not a requirement. It has the same shape as one, but never a label."""

    item: Requirement
    is_heading: bool


def parse_requirements(data: bytes, source_format: SourceFormat) -> ParsedDocument:
    return _parser(data, source_format).parse()


def find_other_text(
    data: bytes, source_format: SourceFormat, requirements: Iterable[Requirement]
) -> tuple[OtherText, ...]:
    """Return the text around these requirements of the same document.

    Every line with a letter or digit is in a requirement, in the heading that names one, or here.
    """
    return _parser(data, source_format).other_text(requirements)


def check_not_empty(document: ParsedDocument, data: bytes, source_format: SourceFormat) -> None:
    """Refuse a file without a word. As a new version it would look as if all text was removed."""
    if not document.requirements and not _WORD.search(read_source(data, source_format)):
        raise EmptyDocumentError("There is no text in this file.")


def read_source(data: bytes, source_format: SourceFormat) -> str:
    """The text that all places in a document count from."""
    laid_out = _read_laid_out(data, source_format)
    return laid_out.source if laid_out else _decode(data)


def page_starts(data: bytes, source_format: SourceFormat) -> tuple[int, ...]:
    """The first line of each page, or nothing if the file has no pages of its own."""
    laid_out = _read_laid_out(data, source_format) if source_format == "pdf" else None
    return laid_out.pages if laid_out else ()


def parser_version(source_format: SourceFormat) -> str:
    reader = {"word": WORD_VERSION, "pdf": PDF_VERSION}.get(source_format)
    return f"{PARSER_VERSION}+{reader}" if reader else PARSER_VERSION


def _read_laid_out(data: bytes, source_format: SourceFormat) -> SourceText | None:
    """Read a file that stores paragraphs or pages. The others are text already."""
    if source_format == "word":
        return read_word(data)
    return read_pdf(data) if source_format == "pdf" else None


def _parser(data: bytes, source_format: SourceFormat) -> "_Parser":
    if laid_out := _read_laid_out(data, source_format):
        return _Parser(laid_out.source, is_text=True, laid_out=laid_out)
    return _Parser(_decode(data), is_text=source_format == "text")


def _decode(data: bytes) -> str:
    try:
        source = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise InvalidDocumentError(f"not valid UTF-8 at byte {error.start}") from error
    if "\0" in source:
        raise InvalidDocumentError("contains NUL characters, so it is not text")
    return source


@dataclass(frozen=True, slots=True)
class _Block:
    """A piece of the document: lines [start, end), 0-based, with its readable text."""

    start: int
    end: int
    text: str
    children: tuple["_Block", ...] = ()
    kind: Literal["text", "list", "group", "code", "other"] = "text"


class _Parser:
    def __init__(self, source: str, *, is_text: bool, laid_out: SourceText | None = None) -> None:
        self.source = source
        self.is_text = is_text  # Whether characters such as * and # are only characters.
        self.laid_out = laid_out
        bom = 1 if source.startswith("\ufeff") else 0
        # The same line endings markdown-it uses; str.splitlines() would also split on U+2028.
        breaks = list(_NEWLINE.finditer(source))
        self.line_starts = [bom, *(match.end() for match in breaks)]
        self.line_ends = [*(match.start() for match in breaks), len(source)]
        self.lines = [
            source[start:end] for start, end in zip(self.line_starts, self.line_ends, strict=True)
        ]
        self.requirements: list[Requirement] = []
        self.issues = [Issue(kind, line) for kind, line in laid_out.issues] if laid_out else []
        self.explained: set[int] = set()  # Lines that are used, or left out on purpose.

    def parse(self) -> ParsedDocument:
        self._read_sections(self.tree().children)
        self._report_unexplained()
        self._report_duplicates()
        return ParsedDocument(
            tuple(self.requirements), tuple(sorted(self.issues, key=lambda issue: issue.line))
        )

    def tree(self) -> SyntaxTreeNode:
        if self.laid_out:
            return SyntaxTreeNode(self.laid_out.tokens)
        readable = self.lines.copy()  # Blanking lines keeps every later line number the same.
        if not self.is_text and (front_matter := _FRONT_MATTER.match("\n".join(self.lines))):
            for number in range(front_matter[0].count("\n") + 1):
                readable[number] = ""

        markdown = MarkdownIt("commonmark").enable("table")
        if self.is_text:
            markdown.disable(["code", "fence", "html_block"])
        return SyntaxTreeNode(markdown.parse("\n".join(readable)))

    def other_text(self, requirements: Iterable[Requirement]) -> tuple[OtherText, ...]:
        used: set[int] = set()
        named: set[tuple[str | None, str]] = set()
        for item in requirements:
            used.update(range(item.line_start - 1, item.line_end))
            named.add((item.label, item.title or ""))

        root = self.tree()
        blocks: dict[int, SyntaxTreeNode] = {}  # The block of each line, as far as Markdown knows.
        for node in root.walk(include_self=False):
            if node.map and node.type in _BLOCKS:
                blocks |= dict.fromkeys(range(*node.map), node)
        paths: dict[int, tuple[str, ...]] = {}  # The headings above a line, where they change.
        path: list[tuple[int, str]] = []
        for node in root.children:
            if node.type == "heading" and node.map:
                level, title = int(node.tag[1:]), " ".join(_inline_lines(node, self.is_text))
                while path and path[-1][0] >= level:
                    path.pop()
                paths[node.map[0]] = _titles(path)
                path.append((level, title))
                paths[node.map[1]] = _titles(path)
                label, rest = _split_label(title)
                if label is not None and (label, rest) in named:
                    used.update(range(*node.map))  # It is shown with its requirement.

        found: list[OtherText] = []
        run: list[int] = []
        above: tuple[str, ...] = ()
        run_above = above
        for number in range(len(self.lines) + 1):
            above = paths.get(number, above)
            has_words = number < len(self.lines) and _WORD.search(self.lines[number]) is not None
            block = blocks.get(number)
            # A block can hold blank lines, such as code. Anything else ends at one.
            if run and (
                number in used
                or block is not blocks.get(run[0])
                or (block is None and not has_words)
            ):
                found.append(self._other(run[0], run[-1], blocks.get(run[0]), run_above))
                run = []
            if has_words and number not in used:
                if not run:
                    run_above = above
                run.append(number)
        return tuple(found)

    def _other(
        self, first: int, last: int, block: SyntaxTreeNode | None, path: tuple[str, ...]
    ) -> OtherText:
        raw = self.source[self.line_starts[first] : self.line_ends[last]]
        start = self.line_starts[first] + len(raw) - len(raw.lstrip())
        source_text = raw.strip()
        text = ""
        if block is not None and block.map:
            if block.type == "tr":
                text = _row_text(block, self.is_text)
            elif block.type == "fence":
                text = block.content
            elif block.type in ("heading", "paragraph"):
                lines = _inline_lines(block, self.is_text)
                if len(lines) == block.map[1] - block.map[0]:
                    lines = lines[first - block.map[0] : last + 1 - block.map[0]]
                text = " ".join(lines)
        if not _WORD.search(text):  # Nothing readable, such as a comment. Show it as written.
            text = source_text
        return OtherText(
            Requirement(
                label=None,
                title=None,
                heading_path=path,
                source_text=source_text,
                text=" ".join(text.split()),
                char_start=start,
                char_end=start + len(source_text),
                line_start=first + 1,
                line_end=last + 1,
            ),
            is_heading=block is not None and block.type == "heading",
        )

    def _read_sections(self, nodes: Sequence[SyntaxTreeNode]) -> None:
        path: list[tuple[int, str]] = []
        position = 0
        while position < len(nodes):
            node = nodes[position]
            position += 1
            if node.type != "heading":
                position -= 1
                body = _until_heading(nodes, position)
                position += len(body)
                self._read_blocks(list(self._blocks(body)), _titles(path))
                continue

            level = int(node.tag[1:])
            heading = next(iter(self._blocks([node])))
            while path and path[-1][0] >= level:
                path.pop()
            label, title = _split_label(heading.text)
            if label is not None:
                self.explained.add(heading.start)
                body = _until_heading(nodes, position)
                position += len(body)
                following = nodes[position] if position < len(nodes) else None
                is_group = following is not None and int(following.tag[1:]) > level
                self._read_labeled_section(
                    heading, label, title, list(self._blocks(body)), _titles(path), is_group
                )
            path.append((level, heading.text))

    def _read_labeled_section(
        self,
        heading: _Block,
        label: str,
        title: str,
        body: list[_Block],
        path: tuple[str, ...],
        is_group: bool,
    ) -> None:
        if title and (_OBLIGATION.search(title) or not (body or is_group)):
            stated = _Block(heading.start, heading.end, title)
            self._add([stated, *body], label, None, path, already_stated=True)
        elif body:
            self._add(body, label, title or None, path)
        elif not is_group:
            self.issues.append(Issue("empty_requirement", heading.start + 1))

    def _read_blocks(
        self, blocks: Sequence[_Block], path: tuple[str, ...], *, inside: bool = False
    ) -> None:
        """Find requirements in blocks. `inside` means the blocks belong to a split requirement."""
        position = 0
        while position < len(blocks):
            block = blocks[position]
            position += 1
            if block.kind == "text":
                label, text = _split_label(block.text)
                if label is None and not _OBLIGATION.search(text):
                    if inside:
                        self.issues.append(Issue("skipped_text", block.start + 1))
                    continue
                parts = [_Block(block.start, block.end, text)]
                introduces_list = text.endswith(":") and position < len(blocks)
                if introduces_list and blocks[position].kind == "list":
                    parts.append(blocks[position])
                    position += 1
                self._add(parts, label, None, path, already_stated=True)
            elif block.kind == "group" and block.children and _is_requirement(block.children[0]):
                first, *rest = block.children
                label, text = _split_label(first.text)
                stated = _Block(first.start, first.end, text)
                self._add([stated, *rest], label, None, path, already_stated=True)
            else:
                self._read_blocks(block.children, path, inside=inside)

    def _add(
        self,
        blocks: list[_Block],
        label: str | None,
        title: str | None,
        path: tuple[str, ...],
        *,
        already_stated: bool = False,
    ) -> None:
        """Add one requirement made of `blocks`, up to the first nested one with its own label."""
        first = 1 if already_stated else 0
        split = next(
            (index for index in range(first, len(blocks)) if _contains_label(blocks[index])),
            len(blocks),
        )
        own = blocks[:split]
        while own and own[-1].kind == "other":  # Such as a trailing horizontal rule.
            own.pop()
        if own:
            self._append(own, label, title, path)
        else:
            self.issues.append(Issue("empty_requirement", blocks[0].start + 1))
        self._read_blocks(blocks[split:], path, inside=True)

    def _append(
        self,
        blocks: list[_Block],
        label: str | None,
        title: str | None,
        path: tuple[str, ...],
    ) -> None:
        first, last = blocks[0].start, blocks[-1].end - 1
        start, end = self.line_starts[first], self.line_ends[last]
        raw = self.source[start:end]
        if not raw.strip():  # Markdown counts some control characters as content.
            self.issues.append(Issue("empty_requirement", first + 1))
            return
        start += len(raw) - len(raw.lstrip())
        end -= len(raw) - len(raw.rstrip())
        while self.line_ends[first] < start:
            first += 1
        while self.line_starts[last] >= end:
            last -= 1
        self.explained.update(range(first, last + 1))
        self.requirements.append(
            Requirement(
                label=label,
                title=title,
                heading_path=path,
                source_text=self.source[start:end],
                text=" ".join(" ".join(_all_text(blocks)).split()),
                char_start=start,
                char_end=end,
                line_start=first + 1,
                line_end=last + 1,
            )
        )

    def _report_unexplained(self) -> None:
        for number, line in enumerate(self.lines):
            if number not in self.explained and (
                _OBLIGATION.search(line) or _split_label(line.strip())[0]
            ):
                self.issues.append(Issue("skipped_text", number + 1))

    def _report_duplicates(self) -> None:
        seen: set[str] = set()
        for item in self.requirements:
            if item.label in seen:
                self.issues.append(Issue("duplicate_label", item.line_start))
            elif item.label is not None:
                seen.add(item.label)

    def _blocks(self, nodes: Iterable[SyntaxTreeNode]) -> Iterator[_Block]:
        """Reduce the Markdown tree to the few kinds of block the rules care about."""
        for node in nodes:
            start, end = node.map or (0, 0)
            match node.type:
                case "paragraph" | "heading":
                    yield from self._paragraph(node, start, end)
                case "bullet_list" | "ordered_list":
                    yield _Block(start, end, "", tuple(self._blocks(node.children)), "list")
                case "list_item":
                    yield _Block(start, end, "", tuple(self._blocks(node.children)), "group")
                case "blockquote":
                    yield _Block(start, end, "", tuple(self._blocks(node.children)), "other")
                case "table":
                    bodies = (part for part in node.children if part.type == "tbody")
                    rows = [row for body in bodies for row in body.children]
                    yield _Block(start, end, "", tuple(self._blocks(rows)), "other")
                case "tr":
                    yield _Block(start, end, _row_text(node, self.is_text))
                case "fence" | "code_block":
                    self.explained.update(range(start, end))
                    yield _Block(start, end, node.content, (), "code")
                case _:
                    yield _Block(start, end, "", (), "other")

    def _paragraph(self, node: SyntaxTreeNode, start: int, end: int) -> Iterator[_Block]:
        """Yield a paragraph, split where a line starts a new labeled requirement."""
        lines = _inline_lines(node, self.is_text)
        if len(lines) != end - start:  # Setext headings, or a line break inside code or a link.
            yield _Block(start, end, "\n".join(lines))
            return
        starts = [0]
        opens_with_label = _split_label(lines[0])[0] is not None
        for index in range(1, len(lines)):
            may_split = opens_with_label or _SENTENCE_END.search(lines[index - 1])
            if may_split and _split_label(lines[index])[0] is not None:
                starts.append(index)
        for first, last in zip(starts, [*starts[1:], len(lines)], strict=True):
            yield _Block(start + first, start + last, "\n".join(lines[first:last]))


def _until_heading(nodes: Sequence[SyntaxTreeNode], position: int) -> Sequence[SyntaxTreeNode]:
    end = position
    while end < len(nodes) and nodes[end].type != "heading":
        end += 1
    return nodes[position:end]


def _titles(path: Iterable[tuple[int, str]]) -> tuple[str, ...]:
    return tuple(" ".join(title.split()) for _, title in path)


def _split_label(text: str) -> tuple[str | None, str]:
    match = _LABEL.match(text)
    return (match["label"], text[match.end() :]) if match else (None, text)


def _is_requirement(block: _Block) -> bool:
    if block.kind != "text":
        return False
    label, text = _split_label(block.text)
    return label is not None or _OBLIGATION.search(text) is not None


def _contains_label(block: _Block) -> bool:
    if block.kind == "text" and _split_label(block.text)[0] is not None:
        return True
    return any(_contains_label(child) for child in block.children)


def _all_text(blocks: Iterable[_Block]) -> Iterator[str]:
    for block in blocks:
        yield block.text
        yield from _all_text(block.children)


def _row_text(row: SyntaxTreeNode, is_text: bool) -> str:
    cells = [" ".join(_inline_lines(cell, is_text)).strip() for cell in row.children]
    return " ".join(cell for cell in cells if cell)


def _inline_lines(node: SyntaxTreeNode, is_text: bool) -> list[str]:
    """Return the readable text of a paragraph, heading or cell, one entry per source line."""
    inline = node.children[0] if node.children else None
    if inline is None:
        return [""]
    if is_text:
        return inline.content.split("\n")
    parts: list[str] = []
    for child in inline.walk(include_self=False):
        match child.type:
            case "text" | "code_inline" | "image":
                parts.append(child.content)
            case "softbreak" | "hardbreak":
                parts.append("\n")
            case "html_inline":
                parts.append(" ")
    return "".join(parts).split("\n")
