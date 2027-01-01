"""PDF files: real ones from Word and a browser, small ones for each layout, and hostile ones."""

import random
import re
import subprocess
import sys
import zlib
from hashlib import sha256
from pathlib import Path

import pytest
from pdffile import BODY, LEFT, assemble, pdf_file, picture, rule, text, turned, written

from specdiff.compare.documents import read_passages
from specdiff.ingest import pdf
from specdiff.ingest.blocks import SourceText, write
from specdiff.ingest.formats import (
    MAX_TEXT_BYTES,
    DocumentTooLargeError,
    InvalidDocumentError,
    InvalidPdfFileError,
)
from specdiff.ingest.pdf_child import RefusedError, read_blocks
from specdiff.ingest.requirements import page_starts, parse_requirements, read_source

FILES = Path(__file__).resolve().parents[2] / "evals" / "company" / "pdf"
LONG = "The supplier shall keep all records of every delivery in a safe place and"  # A full line.
FULL = f"{LONG} hand them over on"


def read(data: bytes) -> SourceText:
    """Like `read_pdf`, but in this program, because starting another one takes half a second."""
    return write(read_blocks(data), "PDF")


def lines(data: bytes) -> list[str]:
    return read(data).source.split("\n")


def kinds(data: bytes) -> list[tuple[str, str]]:
    found = read(data)
    text_of = found.source.split("\n")
    return [
        (token.tag or token.type.removesuffix("_open"), text_of[token.map[0]])
        for token in found.tokens
        if token.map and token.type.endswith("_open") and token.type != "td_open"
    ]


def test_a_real_file_gives_exact_places_and_pages() -> None:
    data = (FILES / "word" / "information-security-policy-v3.2.pdf").read_bytes()
    source = read_source(data, "pdf")
    document = parse_requirements(data, "pdf")
    end = 0
    covered: set[int] = set()
    for passage in read_passages(document, data, "pdf"):
        item = passage.item
        assert source[item.char_start : item.char_end] == item.source_text
        assert end <= item.char_start < item.char_end
        end = item.char_end
        covered |= set(range(item.line_start, item.line_end + 1))
    for number, line in enumerate(source.split("\n"), 1):
        assert number in covered or not re.search(r"[^\W_]", line), line

    starts = page_starts(data, "pdf")
    assert len(starts) == 3
    first = [source.split("\n")[start - 1] for start in starts]
    assert first[0] == "LARKMOOR MEDICAL SUPPLY LTD."
    assert first[1] == "1\tPurpose"
    assert first[2].startswith("6.4\t")
    assert "Page 2" not in source  # It is repeated at the edge of every page.
    assert document.issues == ()


def test_lines_of_a_paragraph_are_joined_and_paragraphs_are_not() -> None:
    page = written(FULL, "request.", y=700) + written("Doors must be locked.", y=660)
    assert lines(pdf_file(page)) == [f"{FULL} request.", "Doors must be locked."]


def test_a_short_line_ends_a_paragraph_without_any_space_below() -> None:
    page = written(FULL, "request.", "Doors must be locked.", FULL, "demand.")
    assert lines(pdf_file(page)) == [
        f"{FULL} request.",
        "Doors must be locked.",
        f"{FULL} demand.",
    ]


def test_an_indent_starts_a_paragraph() -> None:
    page = written(FULL, FULL) + written(FULL, y=672, x=LEFT + 20) + written("demand.", y=658)
    assert lines(pdf_file(page)) == [f"{FULL} {FULL}", f"{FULL} demand."]


@pytest.mark.parametrize(
    ("elsewhere", "expected"),
    [
        ("Every shipment is checked.", "shipment"),  # The whole word is in the document.
        ("A ship-ment is rare.", "ship-ment"),  # Written with a hyphen elsewhere.
        ("Nothing else.", "ship-ment"),  # Nobody knows, so nothing is changed.
    ],
)
def test_a_divided_word_is_joined_only_if_the_document_proves_it(
    elsewhere: str, expected: str
) -> None:
    page = written(f"{LONG} for each ship-", "ment.", y=700) + written(elsewhere, y=640)
    assert lines(pdf_file(page))[0] == f"{LONG} for each {expected}."


def test_a_document_that_divides_words_does_so_everywhere() -> None:
    page = (
        written(f"{LONG} for each ship-", "ment.", y=700)
        + written(f"{LONG} for each pal-", "let.", y=660)
        + written("Every shipment is checked.", y=620)
    )
    assert lines(pdf_file(page))[1] == f"{LONG} for each pallet."


def test_headings_have_levels_and_clauses_keep_their_numbers() -> None:
    page = "\n".join(
        [
            text("Access Policy", y=760, size=22, font="bold"),
            text("1", y=720, size=14, font="bold"),
            text("Doors", x=108, y=720, size=14, font="bold"),
            text("1.1", y=700),
            text(LONG, x=108, y=700),
            text("alarms.", x=108, y=686),
            text("1.2", y=666),
            text("Windows must be shut.", x=108, y=666),
            text("Night shift", y=640, font="bold"),
            text("Guards must patrol.", y=620),
        ]
    )
    assert kinds(pdf_file(page)) == [
        ("h1", "Access Policy"),
        ("h2", "1\tDoors"),
        ("p", f"1.1\t{LONG} alarms."),
        ("p", "1.2\tWindows must be shut."),
        ("h3", "Night shift"),
        ("p", "Guards must patrol."),
    ]


def test_a_clause_with_little_space_after_its_label_keeps_all_its_lines() -> None:
    page = text(f"RET-03 {FULL}", y=700)
    start = 72 + 11 * 3.89  # Where the word after the label begins.
    data = pdf_file(page + text("Supply until then.", x=start, y=686))
    assert lines(data) == [f"RET-03 {FULL} Supply until then."]


def test_a_heading_does_not_go_on_from_a_short_line_of_the_page_before() -> None:
    first = written(FULL, "request.", y=700) + text("Contents", y=600, size=14, font="bold")
    second = text("Purpose", y=760, size=14, font="bold") + text("Doors must be locked.", y=740)
    assert lines(pdf_file(first, second)) == [
        f"{FULL} request.",
        "Contents",
        "Purpose",
        "Doors must be locked.",
    ]


def test_a_label_that_is_broken_in_a_narrow_column_is_one_label() -> None:
    page = text("RET-", y=700) + text("01", y=686) + written(LONG, "alarms.", x=108, y=686)
    data = pdf_file(page + grid([660, 620], [70, 110, 330]) + written("REQ-", "12", y=648, x=75))
    assert lines(data) == [f"RET-01\t{LONG} alarms.", "REQ-12"]
    assert parse_requirements(data, "pdf").requirements[0].label == "RET-01"


def test_points_of_a_list_belong_to_the_sentence_before() -> None:
    page = "\n".join(
        [
            text("The supplier shall keep:", y=700),
            text("\u2022", x=90, y=686),
            text("invoices", x=108, y=686),
            text("\u2022", x=90, y=672),
            text("delivery notes", x=108, y=672),
            text("Doors must be locked.", y=640),
        ]
    )
    data = pdf_file(page)
    assert lines(data) == [
        "The supplier shall keep:",
        "invoices",
        "delivery notes",
        "Doors must be locked.",
    ]
    assert [x.text for x in parse_requirements(data, "pdf").requirements] == [
        "The supplier shall keep: invoices delivery notes",
        "Doors must be locked.",
    ]


def grid(rows: list[float], columns: list[float]) -> str:
    return "\n".join(
        [rule(columns[0], y, columns[-1], y) for y in rows]
        + [rule(x, rows[0], x, rows[-1]) for x in columns]
    )


def test_a_table_with_lines_keeps_its_cells() -> None:
    page = "\n".join(
        [
            grid([720, 700, 670, 650], [70, 200, 330, 460]),
            text("Class", x=75, y=706, font="bold"),
            text("Example", x=205, y=706, font="bold"),
            text("Handling", x=335, y=706, font="bold"),
            text("Secret", x=75, y=686),
            text("Patient details on", x=205, y=686),
            text("delivery notes", x=205, y=674),
            text("Encrypt always", x=335, y=686),
            text("Public", x=75, y=656),
            text("None", x=335, y=656),
        ]
    )
    found = kinds(pdf_file(page))
    assert [line for kind, line in found if kind == "tr"] == [
        "Class\tExample\tHandling",
        "Secret\tPatient details on delivery notes\tEncrypt always",
        "Public\t\tNone",
    ]
    assert [kind for kind, _ in found if kind != "tr"] == ["table", "thead", "tbody", "tbody"]


def test_a_table_without_lines_keeps_its_cells() -> None:
    page = "\n".join(
        [
            text("Orders", x=72, y=700),
            text("95%", x=250, y=700),
            text("monthly", x=400, y=700),
            text("Complaints answered", x=72, y=680),
            text("within 5 days", x=72, y=666),
            text("90%", x=250, y=680),
            text("yearly", x=400, y=680),
        ]
    )
    assert lines(pdf_file(page)) == [
        "Orders\t95%\tmonthly",
        "Complaints answered within 5 days\t90%\tyearly",
    ]


def test_a_table_goes_on_over_two_pages_without_its_repeated_head() -> None:
    def page(top: float, *rows: tuple[str, str]) -> str:
        places = [top - 20 * number for number in range(len(rows) + 1)]
        drawn = [grid(places, [70, 200, 330])]
        for place, (a, b) in zip(places, rows, strict=False):
            font = "bold" if a == "Class" else ""
            drawn += [text(a, 75, place - 14, font=font), text(b, 205, place - 14, font=font)]
        return "\n".join(drawn)

    data = pdf_file(
        page(200, ("Class", "Handling"), ("Public", "None")),
        page(700, ("Class", "Handling"), ("Secret", "Encrypt")) + text("The end.", y=600),
    )
    found = kinds(data)
    assert [kind for kind, _ in found].count("table") == 1
    assert lines(data) == ["Class\tHandling", "Public\tNone", "Secret\tEncrypt", "The end."]
    assert read(data).pages == (1, 3)


def test_two_columns_are_read_one_after_the_other() -> None:
    left = written("Doors must be locked at", "night by the guard.", y=700)
    right = written("Windows must be shut in", "the winter months.", y=700, x=320)
    other = written("Lights stay on.", y=660)
    assert lines(pdf_file(f"{left}\n{other}\n{right}")) == [
        "Doors must be locked at night by the guard.",
        "Lights stay on.",
        "Windows must be shut in the winter months.",
    ]


def test_a_paragraph_goes_on_after_the_page_and_its_footnote() -> None:
    first = text(FULL, y=100) + text("1 See the annex.", y=60, size=8)
    second = written("request.", y=760) + written("Doors must be locked.", y=730)
    found = read(pdf_file(first, second))
    assert found.source.split("\n") == [
        f"{FULL} request.",
        "1 See the annex.",
        "Doors must be locked.",
    ]
    assert found.pages == (1, 3)


def test_text_repeated_at_the_edges_is_left_out_but_not_other_text() -> None:
    pages = [
        "\n".join(
            [
                text("ACME Policy", y=810, size=8),
                text(f"Page {number} of 3", y=30, size=8),
                text("Reserved.", y=500),  # Repeated too, but not at the edge.
                text(f"Clause {number * number} applies.", y=780),
            ]
        )
        for number in (1, 2, 3)
    ]
    assert lines(pdf_file(*pages)) == [
        *("Reserved.", "Clause 1 applies."),
        *("Reserved.", "Clause 4 applies."),
        *("Reserved.", "Clause 9 applies."),
    ]


def test_a_table_of_contents_is_left_out() -> None:
    page = written("Contents", "Purpose ........................ 2", "Scope . . . . . . . 3")
    assert lines(pdf_file(page)) == ["Contents"]


def test_the_number_of_a_footnote_never_becomes_part_of_an_amount() -> None:
    page = text("Within 30", y=700) + text("1", x=118.2, y=705, size=6)
    page += text("days.", x=125, y=700)
    assert lines(pdf_file(page)) == ["Within 30\u00b9 days."]


def test_the_number_of_a_footnote_on_the_same_page_is_left_out() -> None:
    page = text("Within 30", y=700) + text("1", x=118.2, y=704, size=6)
    page += text("days on 5 m", x=125, y=700) + text("1", x=183, y=704, size=6)
    page += text("1", y=84, size=5) + text("From the day of delivery.", x=77, y=80, size=9)
    assert lines(pdf_file(page)) == ["Within 30 days on 5 m\u00b9", "From the day of delivery."]


def test_letters_with_space_between_them_are_still_words() -> None:
    page = f"3 Tc {text('ACME SUPPLY LTD', y=700)} 0 Tc"
    assert lines(pdf_file(page)) == ["ACME SUPPLY LTD"]


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_a_turned_page_is_read_as_it_is_seen(rotate: int) -> None:
    places = {
        0: ("1 0 0 1", 72, 700, 72, 660),
        90: ("0 1 -1 0", 100, 72, 140, 72),
        180: ("-1 0 0 -1", 500, 100, 500, 140),
        270: ("0 -1 1 0", 400, 700, 360, 700),
    }
    matrix, x1, y1, x2, y2 = places[rotate]
    page = turned("Doors must be locked.", x1, y1, matrix) + turned("Shut it.", x2, y2, matrix)
    data = pdf_file(page, rotate=rotate)
    assert lines(data) == ["Doors must be locked.", "Shut it."]


# What cannot be read, or could mislead a reader, is reported.


def problems(data: bytes) -> list[tuple[str, int]]:
    return [(kind, line) for kind, line in read(data).issues]


SENTENCE = text("Doors must be locked.", y=700)


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        (SENTENCE, []),
        (SENTENCE + picture(100, 300, 200, 100), ["unread_content"]),
        (SENTENCE + text("Doors may stay open.", y=650, mode=3), ["hidden_text"]),
        (SENTENCE + text("Doors may stay open.", y=-50), ["hidden_text"]),
        (SENTENCE + turned("DRAFT", 200, 400, "0.7 0.7 -0.7 0.7"), ["unread_content"]),
        (SENTENCE + rule(LEFT, 703.3, 180, 703.3), ["struck_text"]),
        (SENTENCE + rule(LEFT, 698.5, 180, 698.5), []),  # Underlined.
        (
            text("Doors must be locked.", y=700, mode=3) + picture(0, 0, 595, 842),
            ["scanned_text"],
        ),
    ],
)
def test_what_a_reader_should_know_is_reported(page: str, expected: list[str]) -> None:
    data = pdf_file(page)
    assert [kind for kind, _ in problems(data)] == expected
    assert [x for x in lines(data) if x] == ["Doors must be locked."]


def test_a_logo_on_every_page_is_no_content() -> None:
    page = SENTENCE + picture(450, 780, 60, 30)
    assert problems(pdf_file(page, page.replace("Doors", "Gates"))) == []


def test_marks_and_forms_on_top_of_a_page_are_reported() -> None:
    place = "/Rect [72 690 200 720]"
    struck = f"/Subtype /StrikeOut {place} /QuadPoints [72 712 180 712 72 698 180 698]"
    form = f"/Subtype /Widget /FT /Tx /T (name) /V (Jo) {place}"
    comment = f"/Subtype /Text {place} /Contents (Why?)"
    assert problems(pdf_file(SENTENCE, notes=[struck, form, comment])) == [
        ("struck_text", 1),
        ("unread_content", 1),
    ]


def test_a_scanned_page_among_others_is_reported_at_its_page() -> None:
    data = pdf_file(SENTENCE, picture(0, 0, 595, 842), text("Windows must be shut.", y=700))
    found = read(data)
    assert found.issues == (("scanned_page", 2),)
    assert found.pages == (1, 2, 3)


@pytest.mark.parametrize(
    ("page", "reason"), [(picture(0, 0, 595, 842), "scan"), ("", "empty"), (text(" "), "empty")]
)
def test_a_file_without_text_is_refused(page: str, reason: str) -> None:
    with pytest.raises(RefusedError, match=reason):
        read_blocks(pdf_file(page))


# Hostile and broken files.


def packed(content: bytes, spaces: int = 0) -> bytes:
    """One page whose content is packed, with many million spaces after it."""
    packer = zlib.compressobj(1)
    parts = [packer.compress(content)]
    parts += [packer.compress(b" " * 1_000_000) for _ in range(spaces)]
    data = b"".join([*parts, packer.flush()]).decode("latin-1")
    page = "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
    page += "/Resources << /Font << /F1 5 0 R >> >> >>"
    file = assemble(
        [
            "<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            page,
            "@",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        ]
    )
    stream = f"<< /Length {len(data)} /Filter /FlateDecode >>\nstream\n{data}\nendstream"
    return file.replace(b"@", stream.encode("latin-1"))


@pytest.mark.parametrize("data", [b"", b"plain text", b"%PDF-1.7\nnothing", b"PK\x03\x04"])
def test_other_files_are_refused(data: bytes) -> None:
    with pytest.raises(InvalidPdfFileError, match="not a PDF file"):
        read_source(data, "pdf")


def test_people_are_told_why_a_file_is_refused() -> None:
    with pytest.raises(InvalidPdfFileError, match="only pictures"):
        read_source(pdf_file(picture(0, 0, 595, 842)), "pdf")
    locked = pdf_file(SENTENCE).replace(
        b"/Root 1 0 R",
        b"/Root 1 0 R /ID [<00><00>] /Encrypt << /Filter /Standard /V 1 /R 2 /P -4 /O <"
        + b"11" * 32
        + b"> /U <"
        + b"22" * 32
        + b"> >>",
    )
    with pytest.raises(InvalidPdfFileError, match="password"):
        read_source(locked, "pdf")


def test_a_small_pdf_cannot_unpack_into_a_huge_one() -> None:
    data = packed(b"BT /F1 11 Tf 72 700 Td (Doors.) Tj ET\n", spaces=1_200)
    assert len(data) < 10_000_000
    with pytest.raises(InvalidPdfFileError):  # The memory of that program is limited.
        read_source(data, "pdf")


def test_too_much_text_is_refused() -> None:
    line = b"BT /F1 1 Tf 1 0 0 1 10 %d Tm (" + b"x" * 1000 + b") Tj ET\n"
    page = b"".join(line % (n % 800 + 10) for n in range(MAX_TEXT_BYTES // 1000 + 2))
    with pytest.raises(DocumentTooLargeError, match="500 KB"):
        read_source(packed(page), "pdf")


def test_a_reader_that_takes_too_long_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf, "MAX_SECONDS", 0.01)
    with pytest.raises(InvalidPdfFileError, match="took longer"):
        read_source(pdf_file(text("This one is not remembered yet.")), "pdf")


def test_the_program_that_opens_pdf_files_gets_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPECDIFF_OPENAI_API_KEY", "not-a-real-key")
    seen: dict[str, object] = {}

    def run(command: list[str], **options: object) -> subprocess.CompletedProcess[bytes]:
        seen.update(options, command=command)
        return subprocess.CompletedProcess(command, 0, b'{"refused": "scan"}', b"")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(InvalidPdfFileError):
        read_source(pdf_file(text("Who sees the key?")), "pdf")
    assert seen["command"] == [sys.executable, "-I", "-m", "specdiff.ingest.pdf_child"]
    environment = seen["env"]
    assert isinstance(environment, dict)
    assert set(environment) <= {"SYSTEMROOT"}


@pytest.mark.parametrize(
    ("code", "answer"),
    [
        (1, b""),  # It crashed.
        (0, b"not JSON"),
        (0, b'{"blocks": [{"text": "a", "level": 99}]}'),
        (0, b'{"blocks": [], "order": "delete everything"}'),
        (0, b"x" * (pdf.MAX_ANSWER_BYTES + 1)),
    ],
)
def test_the_answer_of_that_program_is_checked(
    monkeypatch: pytest.MonkeyPatch, code: int, answer: bytes
) -> None:
    done = subprocess.CompletedProcess([], code, answer, b"")
    monkeypatch.setattr(subprocess, "run", lambda *_, **__: done)
    with pytest.raises(InvalidPdfFileError, match="damaged"):
        read_source(pdf_file(text(f"Answer {code} {len(answer)} {answer[:30]!r}")), "pdf")


def test_line_breaks_in_that_answer_cannot_move_other_places() -> None:
    answer = pdf._Answer.model_validate_json(
        b'{"blocks": [{"text": "a\\nb", "level": null, "list_level": null, "problems": [], '
        b'"page": 1}]}'
    )
    assert write((x.block() for x in answer.blocks), "PDF").source == "a b"


def test_damaged_pdf_files_never_crash_the_reader() -> None:
    """In a program of its own, because the library is not written in Python."""
    code = """
import random, sys
from pathlib import Path
from specdiff.ingest.pdf_child import RefusedError, read_blocks
chance = random.Random(11)
real = Path(sys.argv[1]).read_bytes()
refused = 0
for _ in range(120):
    data = bytearray(real)
    for _ in range(chance.randint(1, 40)):
        data[chance.randrange(len(data))] = chance.randrange(256)
    try:
        read_blocks(bytes(data))
    except RefusedError:
        refused += 1
print(refused)
"""
    path = FILES / "columns" / "information-security-policy-v3.2.pdf"
    done = subprocess.run(  # noqa: S603 - Our own code.
        [sys.executable, "-c", code, str(path)], capture_output=True, text=True, timeout=100
    )
    assert done.returncode == 0, done.stderr[-2000:]
    small = pdf_file(written(FULL, "request.") + grid([600, 580], [70, 200, 330]))
    chance = random.Random(12)  # noqa: S311 - Not for security.
    for _ in range(300):
        start = chance.randrange(len(small))
        cut = small[:start] + small[start + chance.randint(1, 30) :]
        try:
            read(cut)
        except (RefusedError, InvalidDocumentError):
            pass
    assert BODY == 11


def test_a_file_is_opened_once_and_only_its_text_is_remembered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[int] = []
    ask = pdf._ask_child

    def count(data: bytes) -> pdf._Answer:
        opened.append(len(data))
        return ask(data)

    monkeypatch.setattr(pdf, "_ask_child", count)
    data = pdf_file(text("Doors close at 18:00."))
    kept = pdf._Bytes(data)
    key = sha256(data).digest()
    assert pdf._remembered(key, kept).source == "Doors close at 18:00."
    assert kept.data == b""
    assert pdf.read_pdf(data).source == "Doors close at 18:00."
    assert opened == [len(data)]
