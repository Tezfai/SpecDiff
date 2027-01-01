"""The kinds of file that can be read, their limits, and why a file is refused."""

from typing import Literal

SourceFormat = Literal["markdown", "text", "word", "pdf"]
IssueKind = Literal[
    "duplicate_label",
    "empty_requirement",
    "skipped_text",
    "tracked_changes",
    "hidden_text",
    "struck_text",
    "unread_content",
    "scanned_page",
    "scanned_text",
]

# Bounds the worst case, a file made only of tiny requirements, to about ten seconds.
MAX_TEXT_BYTES = 500_000
# Word and PDF files are packed and can hold pictures, so their size says little about their text.
MAX_FILE_BYTES: dict[SourceFormat, int] = {
    "markdown": MAX_TEXT_BYTES,
    "text": MAX_TEXT_BYTES,
    "word": 10_000_000,
    "pdf": 10_000_000,
}


class InvalidDocumentError(ValueError):
    """The bytes are not UTF-8 text."""


class EmptyDocumentError(InvalidDocumentError):
    """There are no words in the file. The message is for people."""


class InvalidWordFileError(InvalidDocumentError):
    """The bytes are not a Word file that can be read. The message is for people."""


class InvalidPdfFileError(InvalidDocumentError):
    """The bytes are not a PDF file that can be read. The message is for people."""


class DocumentTooLargeError(ValueError):
    """The message is for people."""


def check_size(size: int, source_format: SourceFormat) -> None:
    limit = MAX_FILE_BYTES[source_format]
    if size > limit:
        name = f"{limit // 1_000_000} MB" if limit >= 1_000_000 else f"{limit // 1000} KB"
        raise DocumentTooLargeError(f"The file is larger than {name}.")
