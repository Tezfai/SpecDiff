"""Write small PDF files by hand, so that a test decides where every word stands."""

from collections.abc import Iterable, Sequence

WIDTH, HEIGHT = 595, 842
BODY = 11.0
LEFT = 72.0
_FONTS = {"": "Helvetica", "bold": "Helvetica-Bold"}


def text(
    words: str, x: float = LEFT, y: float = 700, size: float = BODY, font: str = "", mode: int = 0
) -> str:
    """Words at a place. `mode` 3 draws them invisibly."""
    name = "F2" if font == "bold" else "F1"
    return f"\nBT {mode} Tr /{name} {size} Tf 1 0 0 1 {x} {y} Tm ({_escape(words)}) Tj ET"


def turned(words: str, x: float, y: float, matrix: str) -> str:
    return f"\nBT 0 Tr /F1 {BODY} Tf {matrix} {x} {y} Tm ({_escape(words)}) Tj ET"


def written(*lines: str, y: float = 700, x: float = LEFT, step: float = 14) -> str:
    """Lines below each other, with the usual distance."""
    return "\n".join(text(line, x, y - step * number) for number, line in enumerate(lines))


def rule(x1: float, y1: float, x2: float, y2: float) -> str:
    return f"\n{x1} {y1} m {x2} {y2} l S"


def picture(x: float, y: float, width: float, height: float) -> str:
    return f"\nq {width} 0 0 {height} {x} {y} cm /Im Do Q"


def pdf_file(
    *pages: str, rotate: int = 0, notes: Iterable[str] = (), box: Sequence[float] = ()
) -> bytes:
    """Each page is what is drawn on it. `notes` are annotations of the first page."""
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "",
        *(
            f"<< /Type /Font /Subtype /Type1 /BaseFont /{name} /Encoding /WinAnsiEncoding >>"
            for name in _FONTS.values()
        ),
        "<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray "
        "/BitsPerComponent 8 /Length 1 >>\nstream\n0\nendstream",
    ]
    notes = list(notes)
    first_note = len(objects) + 1
    objects += [f"<< /Type /Annot {note} >>" for note in notes]
    kids = []
    for number, content in enumerate(pages):
        data = content.encode("cp1252")
        objects.append(f"<< /Length {len(data)} >>\nstream\n{content}\nendstream")
        extra = f" /Rotate {rotate}" if rotate else ""
        if box:
            extra += f" /CropBox [{' '.join(map(str, box))}]"
        if notes and number == 0:
            places = " ".join(f"{first_note + place} 0 R" for place in range(len(notes)))
            extra += f" /Annots [{places}]"
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {WIDTH} {HEIGHT}]{extra} "
            f"/Contents {len(objects)} 0 R /Resources << /Font << /F1 3 0 R /F2 4 0 R >> "
            "/XObject << /Im 5 0 R >> >> >>"
        )
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    return assemble(objects)


def assemble(objects: Sequence[str], trailer: str = "") -> bytes:
    data = bytearray(b"%PDF-1.7\n")
    places = []
    for number, content in enumerate(objects, 1):
        places.append(len(data))
        data += f"{number} 0 obj\n{content}\nendobj\n".encode("cp1252")
    start = len(data)
    data += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for place in places:
        data += f"{place:010} 00000 n \n".encode()
    size = len(objects) + 1
    data += f"trailer\n<< /Size {size} /Root 1 0 R {trailer}>>\nstartxref\n{start}\n%%EOF".encode()
    return bytes(data)


def _escape(words: str) -> str:
    return words.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
