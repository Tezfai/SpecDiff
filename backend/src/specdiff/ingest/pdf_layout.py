"""Find lines, paragraphs, headings, lists and tables from where the characters stand on the pages.

A PDF file only says which character is drawn where. What belongs together is worked out here from
distances, indents, sizes and drawn lines. Text that is repeated at the edge of the pages, bullets
and the lines of a table of contents are left out. Everything else is kept as it is written, except
that a word which was divided at the end of a line is put together again.
"""

import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from statistics import median

from specdiff.ingest.blocks import Block, Paragraph, Table
from specdiff.ingest.formats import IssueKind

MAX_RULES = 2_000  # Drawn lines on one page. With more it is a drawing, not a table.
_EDGE = 0.12  # The part of a page, at its top and bottom, where repeated text is looked for.
_WIDE = 1.5  # A gap of this many times the size of the text separates two columns.

_BULLET = re.compile(r"(?:[•◦▪▫‣\u2043●○■□❖➢➔✓·\uf000-\uf0ff]\s*|[-\u2013\u2014*o]\s+)(?=\S)")
_LETTER = re.compile(r"(?:\(?[a-z]\)|\(?[ivx]{1,5}\)|\(\d{1,2}\)|\d{1,2}[.)]|[a-z]\.)\s+(?=\S)")
_NUMBER = re.compile(r"(\d{1,3}(?:\.\d{1,3}){0,5})[.)]?\s+(?=\S)")
_LABEL = re.compile(r"\[?[A-Z][A-Z0-9]*(?:[-_][A-Z0-9]+)*[-_]\d+(?:\.\d+)*\]?[:.)]?\s+(?=\S)")
_CONTENTS = re.compile(r"(?:[.\u2026·]\s?){4,}\s*\w{1,6}$")
_ENDS = re.compile(r"[.:;!?][\"'\u2019\u201d)\]]*$")
_DIVIDED = re.compile(r"([^\W\d_]+)[-\u00ad\u2010]$")
_OPEN_HYPHEN = re.compile(r"[^\W_]-$")
_HALF_LABEL = re.compile(r"\[?[A-Z][A-Z0-9]*(?:[-_][A-Z0-9]+)*-")  # In a narrow column.
_RAISED = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
_NOTE = re.compile(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+")
_IS_UNIT = re.compile(r"(?:^|[\W\d])[cdkmµ]?m$")  # Square and cubic metres.

_Style = tuple[float, bool, int]  # Of headings: larger, bold and less deeply numbered first.


@dataclass(frozen=True, slots=True)
class Glyph:
    """One character. Places are in points from the lower left corner of the page."""

    text: str
    left: float
    right: float
    y: float  # Where the line of writing is.
    size: float
    bold: bool


@dataclass(slots=True)
class Page:
    width: float
    height: float
    glyphs: list[Glyph]  # In the order of the file, which is nearly always that of reading.
    across: list[tuple[float, float, float]] = field(default_factory=list)  # Left, right, y.
    down: list[tuple[float, float, float]] = field(default_factory=list)  # Bottom, top, x.
    problems: list[IssueKind] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _Cell:
    grid: "_Grid"
    row: int
    column: int


@dataclass(frozen=True, slots=True)
class _Part:
    text: str
    left: float


@dataclass(eq=False, slots=True)
class _Line:
    page: int
    cell: _Cell | None
    parts: list[_Part]  # More than one if there is a wide gap.
    left: float
    right: float
    y: float
    size: float
    bold: bool
    first_word: float  # Its width.
    starts: list[float]  # Of its first words. One of them is the indent of a clause.
    is_struck: bool

    @property
    def text(self) -> str:
        return "\t".join(part.text for part in self.parts)


@dataclass(eq=False, slots=True)
class _Text:
    """A paragraph before its lines are joined."""

    lines: list[_Line]


@dataclass(eq=False, slots=True)
class _Rows:
    page: int
    lefts: list[float]  # Of the columns.
    rows: list[list[list[_Text]]]


def read_layout(pages: Sequence[Page]) -> list[Block]:
    lines = [_read_lines(page, number) for number, page in enumerate(pages, 1)]
    kept = _without_edges(lines, pages)
    kept = [[x for x in page if not _CONTENTS.search(x.text)] for page in kept]
    for page in kept:
        _drop_note_numbers(page)
    return _Reader(pages, kept).read()


# From characters to lines.


def _read_lines(page: Page, number: int) -> list[_Line]:
    across, down = _merge(page.across), _merge(page.down)
    if len(across) + len(down) > MAX_RULES:
        page.problems.append("unread_content")
        across = down = []
    grids = _find_grids(across, down)
    borders = {(y, left) for grid in grids for left, _, y in grid.across}
    strikes = [rule for rule in across if (rule[2], rule[0]) not in borders]

    found: list[_Line] = []
    run: list[Glyph] = []
    run_cell: _Cell | None = None

    def end() -> None:
        if any(not glyph.text.isspace() for glyph in run):
            found.append(_make_line(run, number, run_cell, strikes))
        run.clear()

    for glyph in page.glyphs:
        middle = (glyph.left + glyph.right) / 2, glyph.y + glyph.size * 0.25
        cell = next((x for grid in grids if (x := grid.cell_at(*middle)) is not None), None)
        if run:
            last = run[-1]
            size = max(glyph.size, last.size)
            is_same = cell == run_cell and abs(glyph.y - last.y) <= 0.5 * size
            if not is_same or glyph.left < last.right - 0.5 * size:
                end()
        run_cell = cell
        run.append(glyph)
    end()
    return found


def _make_line(
    run: Sequence[Glyph],
    page: int,
    cell: _Cell | None,
    strikes: Sequence[tuple[float, float, float]],
) -> _Line:
    glyphs = [glyph for glyph in run if not glyph.text.isspace()]
    size = Counter(round(glyph.size, 1) for glyph in glyphs).most_common(1)[0][0]
    y = next(glyph.y for glyph in glyphs if round(glyph.size, 1) == size)

    # Some headings have a little space after every letter. That does not end a word.
    spaced = {id(b) for a, b in pairwise(run) if a.text.isspace()}
    gaps = [b.left - a.right for a, b in pairwise(glyphs)]
    inner = [gap for gap, b in zip(gaps, glyphs[1:], strict=True) if id(b) not in spaced]
    between = [gap for gap, b in zip(gaps, glyphs[1:], strict=True) if id(b) in spaced]
    spacing = max(median(inner), 0) if len(inner) > 3 else 0
    wide = max(_WIDE * size, 2.5 * median(between) if len(between) > 2 else 0)

    parts: list[_Part] = []
    words: list[str] = []
    left = glyphs[0].left
    first_word = 0.0
    starts = [left]
    for place, glyph in enumerate(glyphs):
        gap = gaps[place - 1] if place else 0
        is_space = place > 0 and (id(glyph) in spaced or gap - spacing > 0.15 * size)
        if is_space and not first_word:
            first_word = glyphs[place - 1].right - glyphs[0].left
        if is_space and len(starts) < 4:
            starts.append(glyph.left)
        if place and gap > wide:
            parts.append(_Part("".join(words), left))
            words, left = [], glyph.left
        elif is_space:
            words.append(" ")
        is_raised = glyph.size < 0.8 * size and glyph.y > y + 0.15 * size
        # Otherwise "30" with the number 1 of a footnote would read as 301.
        words.append(glyph.text.translate(_RAISED) if is_raised else glyph.text)
    parts.append(_Part("".join(words), left))

    struck = sum(
        any(
            left <= (glyph.left + glyph.right) / 2 <= right
            and 0.15 * glyph.size < at - glyph.y < 0.45 * glyph.size
            for left, right, at in strikes
        )
        for glyph in (glyphs if strikes else ())
    )
    return _Line(
        page=page,
        cell=cell,
        parts=parts,
        left=glyphs[0].left,
        right=glyphs[-1].right,
        y=y,
        size=size,
        bold=sum(glyph.bold for glyph in glyphs) > 0.9 * len(glyphs),
        first_word=first_word or glyphs[-1].right - glyphs[0].left,
        starts=starts,
        is_struck=struck > 1,
    )


def _without_edges(lines: list[list[_Line]], pages: Sequence[Page]) -> list[list[_Line]]:
    """Leave out what is repeated at the top or bottom of the pages, such as page numbers."""
    places: dict[str, list[_Line]] = defaultdict(list)
    for line in (line for page in lines for line in page):
        places[re.sub(r"\d+", "#", line.text)].append(line)

    def is_repeated(line: _Line) -> bool:
        numbers = [int(x[:9]) for x in re.findall(r"\d+", line.text)]
        for other in places[re.sub(r"\d+", "#", line.text)]:
            pages_on = other.page - line.page
            if not 0 < abs(pages_on) <= 2 or abs(other.y - line.y) > 3:
                continue
            others = [int(x[:9]) for x in re.findall(r"\d+", other.text)]
            if all(b - a in (0, pages_on) for a, b in zip(numbers, others, strict=True)):
                return True
        return False

    kept = []
    for page, on_page in zip(pages, lines, strict=True):
        dropped: set[int] = set()
        for is_top in (True, False):
            for line in sorted(on_page, key=lambda x: x.y, reverse=is_top):
                in_edge = (
                    line.y > page.height * (1 - _EDGE) if is_top else line.y < page.height * _EDGE
                )
                if not in_edge or not is_repeated(line):
                    break
                dropped.add(id(line))
        kept.append([line for line in on_page if id(line) not in dropped])
    return kept


def _drop_note_numbers(lines: Sequence[_Line]) -> None:
    """Leave out the numbers of footnotes on this page, as they change with every new footnote."""
    notes = {found[0] for line in lines if (found := _NOTE.match(line.text))}

    def drop(found: re.Match[str]) -> str:
        is_unit = _IS_UNIT.search(found.string[: found.start()])
        return found[0] if found[0] not in notes or is_unit else ""

    for line in lines if notes else ():
        parts = [_Part(_NOTE.sub(drop, part.text).strip(), part.left) for part in line.parts]
        line.parts = [part for part in parts if part.text] or line.parts


# Tables with drawn lines.


def _merge(rules: Iterable[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    """Join pieces of the same line. Each has a start, an end and its place on the other axis."""
    groups: list[list[tuple[float, float, float]]] = []
    for rule in sorted(rules, key=lambda rule: rule[2]):
        if groups and rule[2] - groups[-1][-1][2] <= 1:
            groups[-1].append(rule)
        else:
            groups.append([rule])
    merged = []
    for group in groups:
        place = group[0][2]
        start, end = None, 0.0
        for a, b, _ in sorted(group):
            if start is None:
                start, end = a, b
            elif a <= end + 2:
                end = max(end, b)
            else:
                merged.append((start, end, place))
                start, end = a, b
        if start is not None:
            merged.append((start, end, place))
    return merged


@dataclass(eq=False, slots=True)
class _Grid:
    across: list[tuple[float, float, float]]
    down: list[tuple[float, float, float]]
    rows: list[float] = field(init=False)  # Where the rows begin and end, from the top.
    columns: list[float] = field(init=False)
    owners: dict[tuple[int, int], tuple[int, int]] = field(init=False)

    def __post_init__(self) -> None:
        self.rows = _places([rule[2] for rule in self.across])[::-1]
        self.columns = _places([rule[2] for rule in self.down])
        self.owners = {}
        for row in range(len(self.rows) - 1):
            for column in range(len(self.columns) - 1):
                owner = (row, column)
                if column and not self._has_line(self.down, self.columns[column], self.rows, row):
                    owner = self.owners[row, column - 1]
                elif row and not self._has_line(self.across, self.rows[row], self.columns, column):
                    owner = self.owners[row - 1, column]
                self.owners[row, column] = owner

    @staticmethod
    def _has_line(
        rules: list[tuple[float, float, float]], place: float, others: list[float], number: int
    ) -> bool:
        middle = (others[number] + others[number + 1]) / 2
        return any(abs(at - place) <= 2 and a <= middle <= b for a, b, at in rules)

    def cell_at(self, x: float, y: float) -> _Cell | None:
        if not (self.columns[0] <= x <= self.columns[-1] and self.rows[-1] <= y <= self.rows[0]):
            return None
        row = max(sum(y < place for place in self.rows) - 1, 0)
        column = max(sum(x > place for place in self.columns) - 1, 0)
        return _Cell(self, *self.owners[row, column])


def _places(values: Iterable[float]) -> list[float]:
    found: list[float] = []
    for value in sorted(values):
        if not found or value - found[-1] > 2:
            found.append(value)
    return found


def _find_grids(
    across: list[tuple[float, float, float]], down: list[tuple[float, float, float]]
) -> list[_Grid]:
    """Lines that touch each other are one table, if they make at least two cells."""
    left_across, grids = set(range(len(across))), []
    left_down = set(range(len(down)))
    while left_across:
        first = left_across.pop()
        mine: list[int] = [first]
        others: list[int] = []
        waiting = [(True, first)]
        while waiting:
            is_across, place = waiting.pop()
            a, b, at = (across if is_across else down)[place]
            rules, left = (down, left_down) if is_across else (across, left_across)
            touching = [
                x
                for x in left
                if a - 2 <= rules[x][2] <= b + 2 and rules[x][0] - 2 <= at <= rules[x][1] + 2
            ]
            for x in touching:
                left.remove(x)
                (others if is_across else mine).append(x)
                waiting.append((not is_across, x))
        if len(mine) < 2 or len(others) < 2:
            continue
        grid = _Grid([across[x] for x in mine], [down[x] for x in others])
        if len(set(grid.owners.values())) > 1:
            grids.append(grid)
    return grids


# From lines to paragraphs and tables.


class _Reader:
    def __init__(self, pages: Sequence[Page], lines: Sequence[Sequence[_Line]]) -> None:
        self.pages = pages
        self.lines = lines
        every = [line for page in lines for line in page]
        sizes: Counter[float] = Counter()
        for line in every:
            sizes[line.size] += len(line.text) if line.cell is None else 0
        self.body = sizes.most_common(1)[0][0] if sizes else 0.0
        self.leading = _find_leading(lines)
        self.margins = [_find_margins(page) for page in lines]
        self.words = {
            word.lower() for x in every for word in re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", x.text)
        }
        self.divides = any(
            (halves := _halves(a, b)) and "".join(halves) in self.words
            for page in lines
            for a, b in pairwise(page)
        )

    def read(self) -> list[Block]:
        found: list[_Text | _Rows] = []
        starts: list[tuple[int, int]] = []  # Where the pages begin in what was found.
        for number, lines in enumerate(self.lines, 1):
            here = list(self._read_page(lines, number))
            starts.append((len(found), number))
            if here and isinstance(here[0], _Rows):
                if found and isinstance(found[-1], _Rows) and _continue_table(found[-1], here[0]):
                    here.pop(0)
            elif here and (open_text := self._open_text(found, number)) is not None:
                first = here[0]
                if isinstance(first, _Text) and not self._starts_new(open_text, first.lines[0]):
                    open_text.lines += first.lines
                    here.pop(0)
            found += here

        blocks: list[Block] = []
        styles = self._heading_styles(found)
        waiting = [
            (place, Paragraph(problems=list(dict.fromkeys(self.pages[number - 1].problems))))
            for place, number in starts
        ]
        for (_, number), (_, note) in zip(starts, waiting, strict=True):
            note.page = number
        notes = defaultdict(list)
        for place, note in waiting:
            if note.problems:
                notes[place].append(note)
        lefts: list[float] = []  # Of the lists that are open.
        for place, item in enumerate(found):
            blocks += notes[place]
            if isinstance(item, _Rows):
                lefts = []
                blocks.append(self._table(item))
                continue
            paragraph, left = self._paragraph(item, styles)
            if left is None:
                lefts = []
            else:
                while lefts and lefts[-1] > left + 3:
                    lefts.pop()
                if not lefts or left > lefts[-1] + 3:
                    lefts.append(left)
                paragraph.list_level = len(lefts) - 1
            blocks.append(paragraph)
        return blocks + notes[len(found)]

    def _read_page(self, lines: Sequence[_Line], number: int) -> Iterator[_Text | _Rows]:
        done: set[int] = set()
        loose: list[_Line] = []
        rows: _Rows | None = None
        place = 0
        while place < len(lines):
            line = lines[place]
            if line.cell is not None:
                grid = line.cell.grid
                place += 1
                if id(grid) in done:
                    continue
                done.add(id(grid))
                yield from self._texts(loose)
                loose = []
                if rows:
                    yield rows
                    rows = None
                inside = [x for x in lines if x.cell is not None and x.cell.grid is grid]
                yield self._ruled(grid, inside, number)
                continue
            cells, used = self._find_row(lines, place)
            if not cells:
                if rows:
                    yield rows
                    rows = None
                loose.append(line)
                place += 1
                continue
            yield from self._texts(loose)
            loose = []
            row = [list(self._texts(cell, max(x.right for x in cell))) for cell in cells]
            if rows and abs(rows.lefts[0] - line.left) > 3:
                yield rows
                rows = None
            if rows is None:
                rows = _Rows(number, [cell[0].left for cell in cells], [])
            rows.rows.append(row)
            place += used
        yield from self._texts(loose)
        if rows:
            yield rows

    def _ruled(self, grid: _Grid, lines: Sequence[_Line], number: int) -> _Rows:
        cells: dict[tuple[int, int], list[_Line]] = defaultdict(list)
        margins: dict[int, float] = defaultdict(float)
        for line in lines:
            assert line.cell is not None  # noqa: S101 - The caller chose lines in this grid.
            cells[line.cell.row, line.cell.column].append(line)
            margins[line.cell.column] = max(margins[line.cell.column], line.right)
        rows = []
        for row in sorted({row for row, _ in cells}):
            owned = sorted({b for a, b in grid.owners.values() if a == row})
            rows.append(
                [list(self._texts(cells[row, column], margins[column])) for column in owned]
            )
        return _Rows(number, grid.columns, rows)

    def _find_row(self, lines: Sequence[_Line], place: int) -> tuple[list[list[_Line]], int]:
        """The cells of a row without drawn lines, and how many lines it has."""
        first = lines[place]
        cells = [[_only(first, part)] for part in range(len(first.parts))]
        right = first.right
        used = 1
        waiting: list[_Line] = []  # They belong to a cell only if another cell follows.
        returned = False
        for line in lines[place + 1 : place + 40]:
            last = (cells[-1] + waiting)[-1]
            if line.cell is not None:
                break
            if abs(line.y - first.y) <= 1 and line.left > right:
                cells[-1] += waiting
                used += len(waiting) + 1
                waiting = []
                cells += [[_only(line, part)] for part in range(len(line.parts))]
                right = line.right
                returned = True
            elif (
                0 < last.y - line.y <= 1.3 * self._leading(last)
                and len(line.parts) == 1
                and abs(line.left - cells[-1][0].left) <= 3
            ):
                waiting.append(line)
                right = max(right, line.right)
            else:
                break
        if len(cells) > 1:
            cells[-1] += waiting
            used += len(waiting)
        is_clause = len(cells) == 2 and not returned and _marker(first) is not None
        return ([], 0) if len(cells) < 2 or is_clause else (cells, used)

    def _texts(self, lines: Sequence[_Line], margin: float | None = None) -> Iterator[_Text]:
        """Paragraphs. `margin` is the right side of the cell, if the lines are in one."""
        text: _Text | None = None
        for line in lines:
            if text is not None and not self._starts_new(text, line, margin):
                text.lines.append(line)
                continue
            if text is not None:
                yield text
            text = _Text([line])
        if text is not None:
            yield text

    def _starts_new(self, text: _Text, line: _Line, margin: float | None = None) -> bool:
        """Whether this line begins a new paragraph."""
        first, last = text.lines[0], text.lines[-1]
        if _HALF_LABEL.fullmatch(last.text) and line.text[0].isdigit():
            return abs(line.left - last.left) > 2 or last.y - line.y > 1.6 * self._leading(line)
        if abs(line.size - last.size) > 0.5 or line.bold != last.bold:
            return True
        goes_on = line.text[:1].islower()
        has_ended = _ENDS.search(last.text) is not None
        if margin is None:
            margin = self.margins[last.page - 1].get(id(last), last.right)
        # A wrap happens only where the next word had no space any more.
        if last.right + 0.25 * last.size + line.first_word < margin - 0.5:
            is_half_empty = last.right - last.left < 0.5 * (margin - last.left)
            if not goes_on or has_ended or is_half_empty:
                return True
        is_jump = line.page != last.page or line.y > last.y - 0.5 * line.size
        if is_jump:  # To the next page or column.
            return _marker(line) is not None or (has_ended and not goes_on)
        distance, leading = last.y - line.y, self._leading(line)
        if distance > leading + max(1.5, 0.12 * leading) and not (
            goes_on and not has_ended and distance < 1.6 * leading
        ):
            return True
        inner = first.parts[1].left if len(first.parts) > 1 else None
        if last is first:
            if inner is not None and line.left < (first.left + inner) / 2:
                return True  # The other lines of this clause would begin further right.
            is_indent = any(abs(line.left - start) <= 2 for start in first.starts[1:])
            is_further = line.left > first.left + 0.8 * line.size
            if inner is None and is_further and not is_indent and not goes_on:
                return True
        elif not any(
            abs(line.left - left) <= 0.8 * line.size
            for left in (last.left, *(part.left for part in last.parts[1:]))
        ):
            return True
        if (kind := _marker(line)) is None:
            return False
        return len(line.parts) > 1 or has_ended or kind == _marker(first)

    def _leading(self, line: _Line) -> float:
        return self.leading.get(line.size, 1.25 * line.size)

    def _open_text(self, found: Sequence[_Text | _Rows], page: int) -> _Text | None:
        """The paragraph that the next page can continue. Footnotes can stand after it."""
        for item in reversed(found):
            if isinstance(item, _Rows) or item.lines[-1].page != page - 1:
                return None
            if item.lines[-1].size >= 0.92 * self.body:
                return item
        return None

    # From paragraphs and tables to what every reader of files gives.

    def _join(self, text: _Text) -> str:
        joined = text.lines[0].text
        for last, line in pairwise(text.lines):
            halves = _halves(last, line)
            if halves is None:
                joined += line.text if _OPEN_HYPHEN.search(joined) else f" {line.text}"
                continue
            is_divided = joined[-1] == "\u00ad" or "".join(halves) in self.words
            if not is_divided and "-".join(halves) not in self.words:
                is_divided = self.divides
            joined = (joined[:-1] if is_divided else joined) + line.text
        return joined.replace("\u00ad", "")

    def _paragraph(
        self, text: _Text, styles: dict[_Style, int] | None = None
    ) -> tuple[Paragraph, float | None]:
        """A paragraph, and its left side if it is one point of a list."""
        first = text.lines[0]
        joined = self._join(text)
        found = Paragraph(joined, page=first.page)
        if any(line.is_struck for line in text.lines):
            found.problems.append("struck_text")
        if styles and (level := styles.get(self._style(text))) and self._can_be_heading(text):
            found.level = level
            return found, None
        if bullet := _BULLET.match(joined):
            found.text = joined[bullet.end() :]
            return found, first.left
        return found, first.left if _LETTER.match(joined) else None

    def _table(self, item: _Rows) -> Table:
        rows: list[list[list[Block]]] = [
            [[self._paragraph(text)[0] for text in cell] for cell in row] for row in item.rows
        ]
        bold = [
            all(line.bold for cell in row for text in cell for line in text.lines)
            for row in item.rows
        ]
        return Table(rows, has_header=len(rows) > 1 and bold[0] and not all(bold))

    def _style(self, text: _Text) -> _Style:
        number = _NUMBER.match(text.lines[0].text)
        depth = number[1].count(".") if number else 0
        return -text.lines[0].size, not text.lines[0].bold, depth

    def _can_be_heading(self, text: _Text) -> bool:
        first = text.lines[0]
        written = sum(len(line.text) for line in text.lines)
        if len(text.lines) > 3 or _BULLET.match(first.text):
            return False
        if first.size > 1.1 * self.body:
            return written <= 200
        is_sentence = text.lines[-1].text[-1] in ".;,:"
        return first.bold and first.size > 0.95 * self.body and written <= 120 and not is_sentence

    def _heading_styles(self, found: Iterable[_Text | _Rows]) -> dict[_Style, int]:
        styles = {
            self._style(item)
            for item in found
            if isinstance(item, _Text) and self._can_be_heading(item)
        }
        return {style: min(level, 9) for level, style in enumerate(sorted(styles), 1)}


def _only(line: _Line, part: int) -> _Line:
    """One part of a line, as a line of its own cell."""
    if len(line.parts) == 1:
        return line
    is_last = part == len(line.parts) - 1
    mine = line.parts[part]
    return _Line(
        page=line.page,
        cell=None,
        parts=[mine],
        left=mine.left,
        right=line.right if is_last else line.parts[part + 1].left - _WIDE * line.size,
        y=line.y,
        size=line.size,
        bold=line.bold,
        first_word=line.first_word,
        starts=[mine.left],
        is_struck=line.is_struck,
    )


def _marker(line: _Line) -> str | None:
    """What kind of mark a line begins with: a bullet, a letter, a number or a label."""
    text = line.text
    if _BULLET.match(text):
        return "bullet"
    if _LETTER.match(text):
        return "letter"
    if _LABEL.match(text):
        return "label"
    number = _NUMBER.match(text)
    # "12 months" can begin a line of any sentence.
    if number and ("." in number[0] or ")" in number[0] or len(line.parts) > 1):
        return "number"
    return None


def _halves(last: _Line, line: _Line) -> tuple[str, str] | None:
    """The two halves of a word that may have been divided at the end of a line."""
    before = _DIVIDED.search(last.text)
    after = re.match(r"[^\W\d_]+", line.text)
    if before is None or after is None or not after[0][0].islower():
        return None
    return before[1].lower(), after[0].lower()


def _find_margins(lines: Sequence[_Line]) -> dict[int, float]:
    """How far to the right each line of a page could go, by its id."""
    furthest: dict[int, float] = {}
    for line in lines:
        if line.cell is None:
            for part in line.parts:
                key = round(part.left)
                furthest[key] = max(furthest.get(key, 0), line.right)
    ordered = sorted(lines, key=lambda line: line.y)
    heights = [line.y for line in ordered]
    found = {}
    for line in lines:
        margin = max(
            furthest.get(round(part.left) + step, line.right)
            for part in line.parts
            for step in (-1, 0, 1)
        )
        # Text cannot go on into the next column.
        beside = ordered[
            bisect_left(heights, line.y - line.size) : bisect_right(heights, line.y + line.size)
        ]
        found[id(line)] = min([margin, *(x.left for x in beside if x.left > line.right)])
    return found


def _find_leading(pages: Iterable[Sequence[_Line]]) -> dict[float, float]:
    """The usual distance between two lines of a paragraph, for each size of text."""
    certain: dict[float, Counter[float]] = defaultdict(Counter)
    likely: dict[float, Counter[float]] = defaultdict(Counter)
    for lines in pages:
        for a, b in pairwise(lines):
            distance = a.y - b.y
            if a.size == b.size and a.cell == b.cell and 0.9 * a.size < distance < 2.5 * a.size:
                rounded = round(distance * 2) / 2
                likely[a.size][rounded] += 1
                if b.text[:1].islower():
                    certain[a.size][rounded] += 1
    return {
        size: (certain.get(size) or counts).most_common(1)[0][0] for size, counts in likely.items()
    }


def _continue_table(table: _Rows, more: _Rows) -> bool:
    """Add the rows from the next page, without a first row that is only repeated."""
    if (
        more.page != table.page + 1
        or len(more.lefts) != len(table.lefts)
        or any(abs(a - b) > 3 for a, b in zip(table.lefts, more.lefts, strict=True))
    ):
        return False

    def text(row: list[list[_Text]]) -> list[list[str]]:
        return [[line.text for item in cell for line in item.lines] for cell in row]

    is_repeated = bool(more.rows) and text(more.rows[0]) == text(table.rows[0])
    table.rows += more.rows[1:] if is_repeated else more.rows
    table.page = more.page
    return True
