"""Read one PDF file in a program of its own: the file on standard input, JSON on standard output.

The library that opens the file is written in C++. A hostile file could crash it or take control of
it, so this program has no settings, keys or database connection, and it ends after one file.
`pdf.py` starts it, ends it if it takes too long, and checks what it answers.
"""

import ctypes
import json
import sys
from collections import Counter
from collections.abc import Iterator
from math import hypot
from typing import Any

import pypdfium2 as pdfium
import pypdfium2.raw as c

from specdiff.ingest.blocks import Block, Paragraph
from specdiff.ingest.formats import MAX_TEXT_BYTES, IssueKind
from specdiff.ingest.pdf_layout import Glyph, Page, read_layout

MAX_MEMORY = 1_000_000_000
MAX_PAGES = 2_000
MAX_OBJECTS = 200_000  # Drawn on one page.
_MAX_FORMS = 8  # Drawings inside drawings.
_LIGATURES = {
    0xFB00: "ff",
    0xFB01: "fi",
    0xFB02: "fl",
    0xFB03: "ffi",
    0xFB04: "ffl",
    0xFB05: "st",
    0xFB06: "st",
}
_BOLD_NAMES = ("bold", "black", "heavy")

Box = tuple[float, float, float, float]  # Left, bottom, right, top.
Matrix = tuple[float, float, float, float, float, float]


class RefusedError(Exception):
    """`pdf.py` has the message for each reason."""


def main() -> None:
    _limit_memory()
    data = sys.stdin.buffer.read()
    try:
        answer: dict[str, Any] = {"blocks": [_describe(block) for block in read_blocks(data)]}
    except RefusedError as error:
        answer = {"refused": str(error)}
    sys.stdout.buffer.write(json.dumps(answer).encode())


def read_blocks(data: bytes) -> list[Block]:
    try:
        document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as error:
        is_locked = c.FPDF_GetLastError() in (c.FPDF_ERR_PASSWORD, c.FPDF_ERR_SECURITY)
        raise RefusedError("locked" if is_locked else "damaged") from error
    count = len(document)
    if count > MAX_PAGES:
        raise RefusedError("too_many_pages")
    if count == 0:
        raise RefusedError("damaged")
    reader = _Reader(document)
    pages = [reader.read_page(number) for number in range(count)]
    reader.report_pictures(pages)
    if not any(page.glyphs for page in pages):
        is_scan = any("scanned_page" in page.problems for page in pages)
        raise RefusedError("scan" if is_scan else "empty")
    if reader.unknown > 0.2 * reader.known:
        raise RefusedError("unreadable")
    return read_layout(pages)


class _Reader:
    def __init__(self, document: pdfium.PdfDocument) -> None:
        self.document = document
        self.known = self.unknown = 0
        self.pictures: list[list[Box]] = []  # Of each page.

    def read_page(self, number: int) -> Page:
        try:
            page = self.document[number]
            text = page.get_textpage()
        except pdfium.PdfiumError as error:
            raise RefusedError("damaged") from error
        left, bottom, right, top = page.get_cropbox()
        turn = _turned(page.get_rotation(), (left, bottom, right, top))
        width, height = right - left, top - bottom
        if page.get_rotation() in (90, 270):
            width, height = height, width
        found = Page(width, height, [])
        self._read_drawing(page, found, turn)
        self._read_text(text, found, turn)
        self._read_notes(page, found)
        text.close()
        page.close()
        return found

    def _read_text(self, text: pdfium.PdfTextPage, page: Page, turn: Matrix) -> None:
        styles: dict[int, tuple[float, bool, bool]] = {}
        x, y = ctypes.c_double(), ctypes.c_double()
        box, matrix = c.FS_RECTF(), c.FS_MATRIX()
        covered = max((_area(x) for x in self.pictures[-1]), default=0)
        is_scan = covered > 0.5 * page.width * page.height
        hidden = 0
        for place in range(text.count_chars()):
            code = c.FPDFText_GetUnicode(text, place)
            if c.FPDFText_IsGenerated(text, place) == 1 or code in (10, 13):
                continue  # Guesses of the library about spaces. We measure the gaps ourselves.
            c.FPDFText_GetCharOrigin(text, place, x, y)
            c.FPDFText_GetLooseCharBox(text, place, box)
            drawn = c.FPDFText_GetTextObject(text, place)
            key = ctypes.cast(drawn, ctypes.c_void_p).value or 0
            if key not in styles:
                c.FPDFText_GetMatrix(text, place, matrix)
                styles[key] = self._read_style(text, place, drawn, matrix, turn)
            size, is_bold, is_invisible = styles[key]
            origin = _apply(turn, x.value, y.value)
            corners = (
                _apply(turn, box.left, box.bottom),
                _apply(turn, box.right, box.top),
            )
            left, right = sorted(corner[0] for corner in corners)
            in_page = 0 <= (left + right) / 2 <= page.width and 0 <= origin[1] <= page.height
            is_space = chr(code).isspace()
            if size == 0:  # Turned text, such as a stamp across the page.
                if not is_space:
                    _note(page, "unread_content")
                continue
            if not in_page or size < 1 or (is_invisible and not is_scan):
                hidden += not is_space
                continue
            if is_invisible and not is_space:
                _note(page, "scanned_text")
            page.glyphs.append(
                Glyph(self._character(code, page), left, right, origin[1], size, is_bold)
            )
            if len(page.glyphs) > MAX_TEXT_BYTES:
                raise RefusedError("too_much_text")
        self.known += len(page.glyphs)
        if self.known > 2 * MAX_TEXT_BYTES:  # Spaces between columns do not count in the end.
            raise RefusedError("too_much_text")
        if hidden:
            _note(page, "hidden_text")
        if not page.glyphs and self.pictures[-1]:
            page.problems[:] = [x for x in page.problems if x != "unread_content"]
            _note(page, "scanned_page")
            self.pictures[-1] = []

    def _character(self, code: int, page: Page) -> str:
        if code in (0x02, 0xFFFE):  # How the library marks the hyphen of a divided word.
            return "-"
        if code in _LIGATURES:
            return _LIGATURES[code]
        if code < 0x20 or code == 0xFFFD or 0xD800 <= code <= 0xDFFF:
            self.unknown += 1
            _note(page, "unread_content")
            return "\ufffd"
        return " " if chr(code).isspace() else chr(code)

    def _read_style(
        self,
        text: pdfium.PdfTextPage,
        place: int,
        drawn: Any,  # A pointer of the library.
        matrix: c.FS_MATRIX,
        turn: Matrix,
    ) -> tuple[float, bool, bool]:
        """The size as it is seen, whether it is bold, and whether it is drawn invisibly."""
        along = matrix.a * turn[0] + matrix.b * turn[2], matrix.a * turn[1] + matrix.b * turn[3]
        is_level = along[0] > 0 and abs(along[1]) < 0.05 * along[0]
        size = c.FPDFText_GetFontSize(text, place) * hypot(matrix.c, matrix.d)
        name = ctypes.create_string_buffer(200)
        c.FPDFText_GetFontInfo(text, place, name, len(name), ctypes.c_int())
        is_bold = c.FPDFText_GetFontWeight(text, place) >= 600 or any(
            word in name.value.decode("utf-8", "replace").lower() for word in _BOLD_NAMES
        )
        is_invisible = c.FPDFTextObj_GetTextRenderMode(drawn) in (
            c.FPDF_TEXTRENDERMODE_INVISIBLE,
            c.FPDF_TEXTRENDERMODE_CLIP,
        )
        return size if is_level else 0, is_bold, is_invisible

    def _read_drawing(self, page: pdfium.PdfPage, found: Page, turn: Matrix) -> None:
        self.pictures.append([])
        curves = 0
        for number, (item, matrix) in enumerate(_objects(page.raw, turn)):
            if number > MAX_OBJECTS:
                raise RefusedError("too_large")
            kind = c.FPDFPageObj_GetType(item)
            if kind not in (c.FPDF_PAGEOBJ_PATH, c.FPDF_PAGEOBJ_IMAGE):
                continue
            box = _bounds(item, matrix)
            if box is None:
                continue
            left, bottom, right, top = box
            width, height = right - left, top - bottom
            if kind == c.FPDF_PAGEOBJ_IMAGE:
                if width > 20 and height > 20:
                    self.pictures[-1].append(box)
            elif height <= 2 < width:
                found.across.append((left, right, (bottom + top) / 2))
            elif width <= 2 < height:
                found.down.append((bottom, top, (left + right) / 2))
            elif c.FPDFPath_CountSegments(item) > 5:
                curves += 1
            elif _has_outline(item) and width > 2:
                found.across += [(left, right, bottom), (left, right, top)]
                found.down += [(bottom, top, left), (bottom, top, right)]
        if curves > 10:  # Probably a chart or diagram.
            _note(found, "unread_content")

    def report_pictures(self, pages: list[Page]) -> None:
        """A picture at the same place of several pages is decoration, such as a logo."""
        places = Counter(
            tuple(round(x / 3) for x in box) for page in self.pictures for box in set(page)
        )
        for page, boxes in zip(pages, self.pictures, strict=True):
            if "scanned_text" not in page.problems and any(
                places[tuple(round(x / 3) for x in box)] == 1 for box in boxes
            ):
                _note(page, "unread_content")

    def _read_notes(self, page: pdfium.PdfPage, found: Page) -> None:
        """What was filled in or marked on top of the page is not part of its text."""
        for number in range(min(c.FPDFPage_GetAnnotCount(page), MAX_OBJECTS)):
            note = c.FPDFPage_GetAnnot(page, number)
            if not note:
                continue
            kind = c.FPDFAnnot_GetSubtype(note)
            if kind == c.FPDF_ANNOT_STRIKEOUT:
                _note(found, "struck_text")
            elif kind in (c.FPDF_ANNOT_WIDGET, c.FPDF_ANNOT_FREETEXT):
                _note(found, "unread_content")
            c.FPDFPage_CloseAnnot(note)


def _objects(page: Any, turn: Matrix) -> Iterator[tuple[Any, Matrix]]:
    """Everything drawn on a page, also inside drawings that are used as one piece."""
    waiting = [
        (c.FPDFPage_GetObject(page, x), turn, 0) for x in range(c.FPDFPage_CountObjects(page))
    ][::-1]
    while waiting:
        item, matrix, depth = waiting.pop()
        yield item, matrix
        if c.FPDFPageObj_GetType(item) != c.FPDF_PAGEOBJ_FORM or depth == _MAX_FORMS:
            continue
        own = c.FS_MATRIX()
        c.FPDFPageObj_GetMatrix(item, own)
        inside = _combine((own.a, own.b, own.c, own.d, own.e, own.f), matrix)
        waiting += [
            (c.FPDFFormObj_GetObject(item, x), inside, depth + 1)
            for x in range(min(c.FPDFFormObj_CountObjects(item), MAX_OBJECTS))
        ][::-1]
        if len(waiting) > MAX_OBJECTS:
            raise RefusedError("too_large")


def _bounds(item: Any, matrix: Matrix) -> Box | None:
    sides = [ctypes.c_float() for _ in range(4)]
    if not c.FPDFPageObj_GetBounds(item, *sides):
        return None
    left, bottom, right, top = (side.value for side in sides)
    a, b = _apply(matrix, left, bottom), _apply(matrix, right, top)
    return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])


def _has_outline(item: Any) -> bool:
    fill, stroke = ctypes.c_int(), ctypes.c_int()
    c.FPDFPath_GetDrawMode(item, fill, stroke)
    return bool(stroke.value)


def _turned(rotation: int, box: Box) -> Matrix:
    """What brings a place in the file to where it is seen, with the lower left corner at 0."""
    left, bottom, right, top = box
    return {
        0: (1, 0, 0, 1, -left, -bottom),
        90: (0, -1, 1, 0, -bottom, right),
        180: (-1, 0, 0, -1, right, top),
        270: (0, 1, -1, 0, top, -left),
    }[rotation]


def _apply(matrix: Matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c_, d, e, f = matrix
    return a * x + c_ * y + e, b * x + d * y + f


def _combine(first: Matrix, then: Matrix) -> Matrix:
    a, b, c_, d, e, f = first
    g, h, i, j, k, m = then
    return (
        a * g + b * i,
        a * h + b * j,
        c_ * g + d * i,
        c_ * h + d * j,
        e * g + f * i + k,
        e * h + f * j + m,
    )


def _area(box: Box) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])


def _note(page: Page, problem: IssueKind) -> None:
    if problem not in page.problems:
        page.problems.append(problem)


def _describe(block: Block) -> dict[str, Any]:
    if isinstance(block, Paragraph):
        return {
            "text": block.text,
            "level": block.level,
            "list_level": block.list_level,
            "problems": block.problems,
            "page": block.page,
        }
    rows = [[[_describe(x) for x in cell] for cell in row] for row in block.rows]
    return {"rows": rows, "has_header": block.has_header}


def _limit_memory() -> None:
    """So that a small file which unpacks to a huge one ends this program, not the computer."""
    if sys.platform != "win32":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    job = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION: the flags are at byte 16, and the memory of one process
    # at byte 112 of its 144 bytes, in a 64-bit Windows.
    limits = (ctypes.c_uint64 * 18)()
    limits[2] = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    limits[14] = MAX_MEMORY
    process = ctypes.c_void_p(kernel.GetCurrentProcess())
    if not (
        kernel.SetInformationJobObject(job, 9, limits, ctypes.sizeof(limits))
        and kernel.AssignProcessToJobObject(job, process)
    ):
        raise OSError(ctypes.get_last_error(), "cannot limit the memory")


if __name__ == "__main__":
    main()
