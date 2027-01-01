"""Read the text of a PDF file as numbered lines, with its headings, lists and tables.

Every paragraph is one line, and so is a row of a table, with tabs between its cells. Scanned pages
hold only pictures. They are reported, never guessed.

The file is untrusted. It is opened by `pdf_child.py` in a program of its own, which knows no secret
and can only answer with text. Its answer is checked here like any other input.
"""

import os
import subprocess
import sys
from functools import lru_cache
from hashlib import sha256
from threading import BoundedSemaphore

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from specdiff.ingest.blocks import Block, Paragraph, SourceText, Table, write
from specdiff.ingest.formats import (
    MAX_TEXT_BYTES,
    DocumentTooLargeError,
    InvalidPdfFileError,
    IssueKind,
)

# Store with every parsed PDF file. Change it whenever the same bytes could give a different text.
PDF_VERSION = "pdf-v1"
MAX_SECONDS = 60
MAX_ANSWER_BYTES = 50 * MAX_TEXT_BYTES
_AT_ONCE = BoundedSemaphore(2)  # Each can need much memory.
_REMEMBERED = 32

_NOT_PDF = "This is not a PDF file, or it is damaged."
_REFUSED = {
    "damaged": _NOT_PDF,
    "locked": "This PDF file has a password. Save it without one.",
    "scan": "This PDF file holds only pictures of pages, such as a scan. "
    "SpecDiff cannot read those.",
    "empty": "There is no text in this file.",
    "unreadable": "The text of this PDF file cannot be read out. Save it again from the program "
    "that made it, or upload the Word file.",
}
_TOO_LARGE = {
    "too_many_pages": "The PDF file has more than 2,000 pages.",
    "too_much_text": f"The PDF file holds more than {MAX_TEXT_BYTES // 1000} KB of text.",
    "too_large": "A page of the PDF file holds too many drawings.",
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Paragraph(_Strict):
    text: str
    level: int | None = Field(ge=1, le=9)
    list_level: int | None = Field(ge=0, le=1000)
    problems: list[IssueKind]
    page: int = Field(ge=1, le=2_000)

    def block(self) -> Paragraph:
        # A line break or tab would move every place after it.
        text = " ".join(self.text.split("\n"))
        return Paragraph(text, self.level, self.list_level, list(self.problems), page=self.page)


class _Table(_Strict):
    rows: list[list[list[_Paragraph]]]
    has_header: bool

    def block(self) -> Table:
        rows: list[list[list[Block]]] = [
            [[item.block() for item in cell] for cell in row] for row in self.rows
        ]
        return Table(rows, self.has_header)


class _Answer(_Strict):
    refused: str | None = None
    blocks: list[_Paragraph | _Table] = []


def read_pdf(data: bytes) -> SourceText:
    """The same file is asked for again with every excerpt, so the last few are remembered."""
    return _remembered(sha256(data).digest(), _Bytes(data))


class _Bytes:
    """Bytes that are equal to any others, so that only the hash decides what is remembered."""

    def __init__(self, data: bytes) -> None:
        self.data = data

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Bytes)

    def __hash__(self) -> int:
        return 0


@lru_cache(_REMEMBERED)
def _remembered(_key: bytes, data: _Bytes) -> SourceText:
    file, data.data = data.data, b""  # Only the text is remembered, not up to 10 MB of file.
    answer = _ask_child(file)
    if answer.refused in _TOO_LARGE:
        raise DocumentTooLargeError(_TOO_LARGE[answer.refused])
    if answer.refused is not None:
        raise InvalidPdfFileError(_REFUSED.get(answer.refused, _NOT_PDF))
    return write((item.block() for item in answer.blocks), "PDF")


def _ask_child(data: bytes) -> _Answer:
    if b"%PDF-" not in data[:1024]:
        raise InvalidPdfFileError(_NOT_PDF)
    # Only what Windows needs to start a program. No key, password or address is passed on.
    environment = {name: os.environ[name] for name in ("SYSTEMROOT",) if name in os.environ}
    with _AT_ONCE:
        try:
            done = subprocess.run(
                [sys.executable, "-I", "-m", "specdiff.ingest.pdf_child"],
                input=data,
                capture_output=True,
                timeout=MAX_SECONDS,
                env=environment,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as error:
            raise InvalidPdfFileError(
                f"Reading this PDF file took longer than {MAX_SECONDS} seconds."
            ) from error
    if done.returncode != 0 or len(done.stdout) > MAX_ANSWER_BYTES:
        raise InvalidPdfFileError(_NOT_PDF)
    try:
        return _Answer.model_validate_json(done.stdout)
    except ValidationError as error:
        raise InvalidPdfFileError(_NOT_PDF) from error
