"""Word files: real ones made by Word, small ones for each construct, and hostile ones."""

import io
import json
import random
import re
import tracemalloc
import zipfile
from pathlib import Path

import pytest
from wordfile import STRICT_W, document, links, p, pack, parts, run, table, word_file

from specdiff.compare.documents import Passage, compare_documents, read_passages
from specdiff.ingest import word
from specdiff.ingest.formats import (
    MAX_TEXT_BYTES,
    DocumentTooLargeError,
    InvalidDocumentError,
    InvalidWordFileError,
)
from specdiff.ingest.requirements import ParsedDocument, parse_requirements, read_source

FILES = Path(__file__).parent / "word"


def lines(data: bytes) -> list[str]:
    return read_source(data, "word").split("\n")


def passages(data: bytes) -> tuple[Passage, ...]:
    """Read a file and check the rules that every result must obey."""
    source = read_source(data, "word")
    parsed = parse_requirements(data, "word")
    found = read_passages(parsed, data, "word")
    end = 0
    for passage in found:
        item = passage.item
        assert source[item.char_start : item.char_end] == item.source_text
        assert item.source_text == item.source_text.strip() != ""
        assert end <= item.char_start < item.char_end
        assert item.line_start == source.count("\n", 0, item.char_start) + 1
        assert item.line_end == source.count("\n", 0, item.char_end) + 1
        end = item.char_end
    covered = {n for x in found for n in range(x.item.line_start, x.item.line_end + 1)}
    for number, line in enumerate(source.split("\n"), 1):
        assert number in covered or not re.search(r"[^\W_]", line), line
    return found


def issues(document: ParsedDocument) -> list[tuple[str, int]]:
    return [(issue.kind, issue.line) for issue in document.issues]


def shown(data: bytes) -> list[tuple[str, str | None, str]]:
    return [(x.kind, x.item.label, x.item.text) for x in passages(data)]


@pytest.mark.parametrize("name", ["retention-v1", "retention-v2", "retention-tracked"])
def test_nothing_that_word_shows_is_missing_or_added(name: str) -> None:
    """Word's own list of paragraphs is the reference."""
    said: list[str] = json.loads((FILES / f"{name}.paragraphs.json").read_text(encoding="utf-8"))
    contents = [text for text in said if re.search(r"\t\d+\r$", text)]
    assert len(contents) == 5
    if name == "retention-tracked":  # Word lists deleted words too.
        said = [text.replace("Example CompanySample Company", "Sample Company") for text in said]
    expected = " ".join(text for text in said if text not in contents)
    expected = re.sub(r"[\r\x07\x02]", " ", expected)
    extra = ("Counted from the day the account is closed.", "Questions? Ask the privacy office.")

    data = (FILES / f"{name}.docx").read_bytes()
    text = " ".join(read_source(data, "word").split())
    for sentence in extra:
        assert text.count(sentence) == 1
        text = text.replace(sentence, "")
    assert text.split() == expected.split()
    passages(data)


def test_real_word_files_are_compared() -> None:
    old, new = (
        read_passages(parse_requirements(data, "word"), data, "word")
        for data in ((FILES / f"retention-v{number}.docx").read_bytes() for number in (1, 2))
    )
    changed = [row for row in compare_documents(old, new).rows if row.outcome != "same"]
    quotes = [
        (old[row.group.old[0]].item.label, difference.old and difference.old.text)
        for row in changed
        if row.assessment
        for difference in row.assessment.differences
    ]
    assert (None, "30 days") in quotes
    assert ("RET-002", "90 days") in quotes
    assert len(changed) == 3
    by_label = {passage.item.label: passage.item for passage in new}
    assert by_label["RET-003"].text == (
        "Backups Backups must be encrypted. Keys must be stored separately."
    )
    assert by_label["RET-001"].heading_path == ("Data Retention Policy", "Schedule")


def test_pending_changes_are_read_as_accepted_and_reported() -> None:
    data = (FILES / "retention-tracked.docx").read_bytes()
    assert "This policy explains how long Sample Company keeps personal data." in lines(data)
    assert issues(parse_requirements(data, "word")) == [("tracked_changes", 5)]


def test_headings_come_from_styles_in_any_language() -> None:
    data = word_file(
        p("Policy", "Titel")
        + p("Access", "berschrift1")
        + p("Doors", "Clause")
        + p("Doors are locked.")
        + p("Level", more='<w:outlineLvl w:val="0"/>')
        + p("Not a heading", "berschrift1", more='<w:outlineLvl w:val="9"/>')
        + p("Text", "LoopA")
        + p("Text", "Unknown")
    )
    found = passages(data)
    assert [x.kind for x in found] == ["heading"] * 3 + ["text", "heading"] + ["text"] * 3
    assert found[3].item.heading_path == ("Policy", "Access", "Doors")
    assert found[5].item.heading_path == ("Policy", "Level")


def test_lists_keep_nested_items_with_their_requirement() -> None:
    data = word_file(
        p("Rules", level=0)
        + p("Staff must:", level=1)
        + p("lock doors", level=2)
        + p()
        + p("close windows", level=2)
        + p("Visitors may enter.", "Bullet")
        + p("After the list.")
        + p("Deep first", level=8)
        + p("Then less deep", level=3)
        + p("No list", "Bullet", more='<w:numPr><w:numId w:val="0"/></w:numPr>')
    )
    assert shown(data) == [
        ("text", None, "Rules"),
        ("requirement", None, "Staff must: lock doors close windows"),
        ("requirement", None, "Visitors may enter."),
        ("text", None, "After the list."),
        ("text", None, "Deep first"),
        ("text", None, "Then less deep"),
        ("text", None, "No list"),
    ]


def test_a_sentence_keeps_the_whole_list_that_it_introduces() -> None:
    data = word_file(p("Staff must:") + p("lock doors", level=0) + p("close windows", level=0))
    assert shown(data) == [("requirement", None, "Staff must: lock doors close windows")]


def test_tables_are_read_row_by_row() -> None:
    data = word_file(
        table(
            ["ID", "Required"],
            ["SEC-1", "Doors must be locked."],
            ["", "Windows are closed."],
            ["SEC-2", p("Keys must be counted.") + p("Daily.", level=0) + p("At noon.", level=0)],
            [p("Two") + p("paragraphs"), "Here"],
            ["Outer", table(["SEC-3", "It shall work."])],
            header=True,
        )
        + table([p("Frame", "berschrift1") + p("Inside a frame.")])
    )
    assert shown(data) == [
        ("text", None, "ID Required"),
        ("requirement", "SEC-1", "Doors must be locked."),
        ("text", None, "Windows are closed."),
        ("requirement", "SEC-2", "Keys must be counted. Daily. At noon."),
        ("text", None, "Two"),
        ("text", None, "paragraphs"),
        ("text", None, "Here"),
        ("text", None, "Outer"),
        ("requirement", "SEC-3", "It shall work."),
        ("heading", None, "Frame"),
        ("text", None, "Inside a frame."),
    ]
    assert lines(data)[1] == "SEC-1\tDoors must be locked."


FIELD = '<w:r><w:fldChar w:fldCharType="{}"/></w:r>'
BOX = "<w:txbxContent>" + p("In a box.") + "</w:txbxContent>"


@pytest.mark.parametrize(
    ("body", "expected", "problems"),
    [
        (p(run("Doors ") + run("are") + run(" locked")), ["Doors are locked"], []),
        (p(run("one") + "<w:r><w:br/><w:t>two</w:t></w:r>"), ["one", "two"], []),
        (p(run("a") + "<w:r><w:tab/></w:r>" + run("b")), ["a\tb"], []),
        (p(run("co") + "<w:r><w:noBreakHyphen/></w:r>" + run("op")), ["co\u2011op"], []),
        (p(run("a\nb\tc&#13;d")), ["a b c d"], []),
        (p("<w:r><w:t> trimmed </w:t></w:r>"), ["trimmed"], []),
        (p(run("*not* #markup# 1 &lt; 2")), ["*not* #markup# 1 < 2"], []),
        (p('<w:hyperlink w:anchor="x">' + run("link") + "</w:hyperlink>"), ["link"], []),
        (
            p(FIELD.format("begin") + "<w:r><w:instrText>PAGE</w:instrText></w:r>" + run("7")),
            ["7"],
            [],
        ),
        (p(run("a") + "<w:del>" + run("x") + "</w:del>"), ["a"], ["tracked_changes"]),
        (p(run("a") + "<w:ins>" + run("b") + "</w:ins>"), ["ab"], ["tracked_changes"]),
        (p("<w:moveFrom>" + run("x") + "</w:moveFrom>"), [""], ["tracked_changes"]),
        (p("a", more="<w:rPr><w:del/></w:rPr>"), ["a"], ["tracked_changes"]),
        (p(run("a") + run("x", "<w:vanish/>")), ["a"], ["hidden_text"]),
        (p(run("a") + run("b", '<w:vanish w:val="0"/>')), ["ab"], []),
        (p(run("a", "<w:strike/>")), ["a"], ["struck_text"]),
        (p(run("a") + "<w:r><w:drawing><a:blip/></w:drawing></w:r>"), ["a"], ["unread_content"]),
        (p(run("a") + "<w:r><w:sym/></w:r>"), ["a"], ["unread_content"]),
        (p(run("a") + "<m:oMath><m:r><m:t>x</m:t></m:r></m:oMath>"), ["a"], ["unread_content"]),
        (p("a") + "<w:altChunk/>", ["a", ""], ["unread_content"]),
        (p(run("a") + "<w:r><w:pict><v:shape/></w:pict></w:r>"), ["a"], []),
        (p(run("a") + f"<w:r><w:drawing>{BOX}</w:drawing></w:r>"), ["a", "In a box."], []),
        (
            p(
                "<w:r><mc:AlternateContent>"
                f"<mc:Choice><w:drawing>{BOX}</w:drawing></mc:Choice>"
                f"<mc:Fallback><w:pict>{BOX}</w:pict></mc:Fallback></mc:AlternateContent></w:r>"
            ),
            ["", "In a box."],
            [],
        ),
        ("<w:sdt><w:sdtPr/><w:sdtContent>" + p("a") + "</w:sdtContent></w:sdt>", ["a"], []),
        (
            '<w:sdt><w:sdtPr><w:docPartObj><w:docPartGallery w:val="Table of Contents"/>'
            "</w:docPartObj></w:sdtPr><w:sdtContent>" + p("a 1") + "</w:sdtContent></w:sdt>",
            [""],
            [],
        ),
        (p("Access 4", "TOC1") + p("Access", "berschrift1"), ["Access"], []),
        (
            "<w:tbl><w:tr><w:trPr><w:del/></w:trPr><w:tc>" + p("x") + "</w:tc></w:tr></w:tbl>",
            [""],
            ["tracked_changes"],
        ),
        (
            "<w:tbl><w:tr><w:trPr><w:ins/></w:trPr><w:tc>"
            + p("a")
            + "</w:tc><w:tc>"
            + p("b")
            + "</w:tc></w:tr></w:tbl>",
            ["a\tb"],
            ["tracked_changes"],
        ),
    ],
)
def test_each_construct(body: str, expected: list[str], problems: list[str]) -> None:
    data = word_file(body)
    passages(data)
    assert lines(data) == expected
    assert [issue.kind for issue in parse_requirements(data, "word").issues] == problems


def test_a_footnote_follows_its_paragraph_once() -> None:
    mark = '<w:r><w:footnoteReference w:id="{}"/></w:r>'
    data = word_file(
        p(run("Data is kept.") + mark.format(2) + mark.format(2))
        + p(run("Next.") + mark.format(2) + mark.format(9)),
        {0: p("separator"), 2: p("Except backups.")},
    )
    assert lines(data) == ["Data is kept.", "Except backups.", "Next."]
    assert issues(parse_requirements(data, "word")) == [("unread_content", 3)]


def test_strict_files_are_read_too() -> None:
    content = parts("")
    content["word/document.xml"] = document(p("Doors must be locked."), STRICT_W)
    assert shown(pack(content)) == [("requirement", None, "Doors must be locked.")]


def test_random_files_lose_no_word() -> None:
    chance = random.Random(7)  # noqa: S311 - Not for security.
    for _ in range(150):
        words: list[str] = []

        def text() -> str:
            made = [f"w{len(words) + n}" for n in range(chance.randint(0, 3))]  # noqa: B023
            words.extend(made)  # noqa: B023
            if chance.random() < 0.3:
                words.append("must")  # noqa: B023
                made.append("must")
            return " ".join(made)

        def block(depth: int = 0) -> str:
            kind = chance.random()
            if kind < 0.2 and depth < 3:
                width = chance.randint(1, 3)
                return table(
                    *[
                        [
                            "".join(block(depth + 1) for _ in range(chance.randint(1, 3)))
                            for _ in range(width)
                        ]
                        for _ in range(chance.randint(1, 3))
                    ],
                    header=chance.random() < 0.5,
                )
            style = chance.choice(["", "", "Titel", "berschrift1", "Clause", "Bullet"])
            level = chance.choice([None, None, 0, 1, 2, 5])
            return p(run(text()) + "<w:r><w:br/></w:r>" + run(text()), style, level)

        data = word_file("".join(block() for _ in range(chance.randint(1, 8))))
        found = passages(data)
        assert re.findall(r"\w+", " ".join(x.item.source_text for x in found)) == words


# Hostile and damaged files.

SIMPLE = parts(p("Doors must be locked."))


def changed(**replaced: str) -> bytes:
    names = {"main": "word/document.xml", "rels": "_rels/.rels", "styles": "word/styles.xml"}
    return pack(SIMPLE | {names[name]: text for name, text in replaced.items()})


def twice() -> bytes:
    file = io.BytesIO(pack(SIMPLE))
    with zipfile.ZipFile(file, "a") as archive, pytest.warns(UserWarning):
        archive.writestr("word/document.xml", document(p("Something else.")))
    return file.getvalue()


def locked() -> bytes:
    """Mark every part as having a password."""
    data = bytearray(pack(SIMPLE))
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        for match in re.finditer(re.escape(signature), bytes(data)):
            data[match.start() + offset] |= 1
    return bytes(data)


DTD = '<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY f SYSTEM "file:///etc/passwd">]>'


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"Doors must be locked.",
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600,
        pack({}),
        pack({"word/document.xml": document(p("No link leads here."))}),
        changed(rels=links(officeDocument="missing.xml")),
        changed(rels=links(officeDocument="../../../../etc/passwd")),
        changed(
            rels=links(officeDocument="word/document.xml").replace(
                "Target=", 'TargetMode="External" Target='
            )
        ),
        changed(main="<w:document"),
        changed(main="<document/>"),
        changed(main=document(p("a")).replace("?>", f"?>{DTD}")),
        changed(styles=f"{DTD}<styles>&a;</styles>"),
        changed(main=document("<w:sdt>" * 5_000 + "</w:sdt>" * 5_000)),
        twice(),
        locked(),
        pack(SIMPLE, zipfile.ZIP_DEFLATED)[:-40],
    ],
)
def test_unusable_files_are_refused(data: bytes) -> None:
    with pytest.raises(InvalidWordFileError):
        parse_requirements(data, "word")


def test_a_password_or_old_file_gets_its_own_message() -> None:
    with pytest.raises(InvalidWordFileError, match="password"):
        read_source(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "word")


def test_a_small_file_cannot_unpack_into_a_huge_one() -> None:
    data = changed(main=document(" " * 200_000_000))
    assert len(data) < 1_000_000
    tracemalloc.start()
    try:
        with pytest.raises(DocumentTooLargeError):
            read_source(data, "word")
        assert tracemalloc.get_traced_memory()[1] < 3 * word.MAX_XML_BYTES
    finally:
        tracemalloc.stop()


def test_the_limit_counts_all_parts_together(monkeypatch: pytest.MonkeyPatch) -> None:
    sizes = [len(text) for text in SIMPLE.values()]
    monkeypatch.setattr(word, "MAX_XML_BYTES", sum(sizes))
    read_source(pack(SIMPLE), "word")
    monkeypatch.setattr(word, "MAX_XML_BYTES", sum(sizes) - 1)
    with pytest.raises(DocumentTooLargeError):
        read_source(pack(SIMPLE), "word")


def test_the_text_has_the_same_limit_as_a_text_file() -> None:
    assert len(read_source(word_file(p("x" * MAX_TEXT_BYTES)), "word")) == MAX_TEXT_BYTES
    with pytest.raises(DocumentTooLargeError):
        read_source(word_file(p("\u00e9" * (MAX_TEXT_BYTES // 2 + 1))), "word")


def test_the_text_limit_counts_the_line_breaks_between_paragraphs() -> None:
    half = p("x" * (MAX_TEXT_BYTES // 2 - 1))
    assert len(read_source(word_file(half + half + p()), "word")) == MAX_TEXT_BYTES
    with pytest.raises(DocumentTooLargeError):
        read_source(word_file(half + half + p() + p()), "word")


def test_the_number_of_elements_is_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    count = sum(len(re.findall(r"<[\w]", text)) for text in SIMPLE.values())
    monkeypatch.setattr(word, "MAX_ELEMENTS", count)
    read_source(pack(SIMPLE), "word")
    monkeypatch.setattr(word, "MAX_ELEMENTS", count - 1)
    with pytest.raises(DocumentTooLargeError):
        read_source(pack(SIMPLE), "word")


def test_the_depth_is_limited() -> None:
    around = 5  # The document, its body, and the paragraph with its text.
    for depth, fits in ((word.MAX_DEPTH - around, True), (word.MAX_DEPTH - around + 1, False)):
        data = word_file("<w:sdt>" * depth + p("Deep.") + "</w:sdt>" * depth)
        if fits:
            assert lines(data) == ["Deep."]
        else:
            with pytest.raises(InvalidWordFileError) as refused:
                read_source(data, "word")
            assert refused.value.__cause__ is None  # By the limit, not by a crash.


def test_deep_but_allowed_nesting_is_read() -> None:
    body = p("Doors must be locked.")
    for _ in range(45):
        body = table(["a", body])
    assert "a\tDoors must be locked." in lines(word_file(body))
    passages(word_file(body))


def test_damaged_files_never_crash_the_reader() -> None:
    chance = random.Random(11)  # noqa: S311 - Not for security.
    real = (FILES / "retention-v1.docx").read_bytes()
    refused = 0
    for _ in range(400):
        data = bytearray(real)
        for _ in range(chance.randint(1, 4)):
            data[chance.randrange(len(data))] = chance.randrange(256)
        try:
            parse_requirements(bytes(data), "word")
        except (InvalidDocumentError, DocumentTooLargeError):
            refused += 1
    assert refused > 50
    xml = parts(p("Doors") + table(["a", "b"]))["word/document.xml"]
    for _ in range(1_000):
        start = chance.randrange(len(xml))
        cut = xml[:start] + xml[start + chance.randint(1, 30) :]
        try:
            parse_requirements(changed(main=cut), "word")
        except (InvalidDocumentError, DocumentTooLargeError):
            refused += 1
