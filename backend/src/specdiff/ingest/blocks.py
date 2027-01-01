"""Turn paragraphs and tables, however a file stores them, into numbered lines of text.

Readers of Word and PDF files find the paragraphs and tables. This writes them as lines, with tokens
like those of markdown-it, so that one parser finds the requirements in every kind of file.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from markdown_it.token import Token

from specdiff.ingest.formats import MAX_TEXT_BYTES, DocumentTooLargeError, IssueKind


@dataclass(frozen=True, slots=True)
class SourceText:
    source: str
    tokens: tuple[Token, ...]  # As markdown-it would give them, so that one parser reads all files.
    issues: tuple[tuple[IssueKind, int], ...]  # With a 1-based line.
    pages: tuple[int, ...] = ()  # The first line of each page, if the file has pages.


@dataclass(slots=True)
class Paragraph:
    text: str = ""
    level: int | None = None  # Of a heading. The title of the document is 0.
    list_level: int | None = None
    problems: list[IssueKind] = field(default_factory=list)
    # What belongs to it and follows it, such as footnotes and text boxes. Read when it is written.
    attached: list[Iterable["Paragraph | Table"]] = field(default_factory=list)
    page: int | None = None  # From 1.


@dataclass(slots=True)
class Table:
    rows: list[list[list["Paragraph | Table"]]]  # Rows of cells.
    has_header: bool


Block = Paragraph | Table


def write(blocks: Iterable[Block], file_name: str) -> SourceText:
    """`file_name` says what kind of file this is, for the message that it is too large."""
    writer = _Writer(f"The {file_name} file holds more than {MAX_TEXT_BYTES // 1000} KB of text.")
    writer.write(blocks)
    return SourceText(
        "\n".join(writer.lines),
        tuple(writer.tokens),
        tuple(dict.fromkeys(writer.issues)),
        tuple(writer.pages),
    )


class _Writer:
    def __init__(self, too_much_text: str) -> None:
        self.too_much_text = too_much_text
        self.lines: list[str] = []
        self.size = -1  # Of the text in bytes. The last line has no line break after it.
        self.tokens: list[Token] = []
        self.issues: list[tuple[IssueKind, int]] = []
        self.pages: list[int] = []

    def write(self, blocks: Iterable[Block]) -> None:
        lists: list[tuple[int, Callable[[], None], Callable[[], None]]] = []

        def close(level: int) -> None:
            while lists and lists[-1][0] >= level:
                _, end_list, end_item = lists.pop()
                end_item()
                end_list()

        for block in blocks:
            if isinstance(block, Table):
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

    def _write_paragraph(self, paragraph: Paragraph) -> None:
        self._start(paragraph)
        if paragraph.level is None:
            self._write_text("paragraph", "p", [paragraph.text])
        else:
            self._write_text("heading", f"h{paragraph.level}", [paragraph.text])
        self._write_attached(paragraph)

    def _start(self, paragraph: Paragraph) -> None:
        """Note what is known about the line that comes next."""
        line = len(self.lines) + 1
        self.issues += [(problem, line) for problem in paragraph.problems]
        while paragraph.page is not None and len(self.pages) < paragraph.page:
            self.pages.append(line)

    def _write_attached(self, paragraph: Paragraph) -> None:
        for blocks in paragraph.attached:
            self.write(blocks)

    def _write_text(self, kind: str, tag: str, cells: list[str]) -> None:
        """Add the lines of one paragraph, heading or row, and its tokens if it is not empty."""
        text = "\t".join(cells).rstrip("\t")
        end = self._open(kind, tag)
        self.lines += text.split("\n")
        self.size += len(text.encode()) + 1
        if self.size > MAX_TEXT_BYTES:
            raise DocumentTooLargeError(self.too_much_text)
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

    def _write_table(self, table: Table) -> None:
        if all(len(row) <= 1 for row in table.rows):  # Only a frame around ordinary text.
            self.write(block for row in table.rows for cell in row for block in cell)
            return
        end_table = self._open("table")
        for number, row in enumerate(table.rows):
            is_header = number == 0 and table.has_header
            end_part = self._open("thead" if is_header else "tbody")
            self._write_row(row)
            end_part()
        end_table()

    def _write_row(self, row: list[list[Block]]) -> None:
        cells = [
            [block for block in cell if isinstance(block, Table) or block.text.strip()]
            for cell in row
        ]
        texts = [cell[0].text if cell and isinstance(cell[0], Paragraph) else "" for cell in cells]
        everything = [block for cell in row for block in cell]
        if all(len(cell) <= 1 and not isinstance((*cell, None)[0], Table) for cell in cells):
            paragraphs = [block for block in everything if isinstance(block, Paragraph)]
            for item in paragraphs:
                self._start(item)
            self._write_text("tr", "tr", texts)
            for item in paragraphs:
                self._write_attached(item)
        elif len(cells) > 1 and len(cells[0]) == 1 and texts[0]:
            # What the first cell names, such as a requirement, continues in the other cells.
            end = self._open("list_item")
            self.write(everything)
            end()
        else:
            self.write(everything)

    def _open(self, kind: str, tag: str = "") -> Callable[[], None]:
        """Add an opening token now, and return what adds the closing one."""
        opening = Token(f"{kind}_open", tag, 1, map=[len(self.lines), len(self.lines)])
        self.tokens.append(opening)

        def end() -> None:
            opening.map = [(opening.map or [0])[0], len(self.lines)]
            self.tokens.append(Token(f"{kind}_close", tag, -1))

        return end
