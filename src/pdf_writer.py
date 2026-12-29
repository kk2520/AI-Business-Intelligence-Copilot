"""A small PDF writer: text, lines, rectangles and pages, without another package.

It uses the Helvetica font that every PDF reader has. That font only covers Western
European letters; others, such as Arabic, are replaced by "?" and counted.
"""

import zlib

WIDTH, HEIGHT = 595.0, 842.0  # A4 in points
# Letter widths in thousandths of the font size, from character 32 to 126.
_REGULAR = [
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
    *[556] * 10, 278, 278, 584, 584, 584, 556, 1015,
    667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778,
    722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333,
    556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556,
    333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
]  # fmt: skip
_BOLD = [
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
    *[556] * 10, 333, 333, 584, 584, 584, 611, 975,
    722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778, 667, 778,
    722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333,
    556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611,
    389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,
]  # fmt: skip
Color = tuple[float, float, float]


def get_text_width(text: str, size: float, bold: bool = False) -> float:
    widths = _BOLD if bold else _REGULAR
    total = sum(widths[ord(c) - 32] if 32 <= ord(c) <= 126 else 600 for c in text)
    return total * size / 1000


def fit_text(text: str, width: float, size: float, bold: bool = False) -> str:
    """Shorten a text to a width; the dots show that something is missing."""
    if get_text_width(text, size, bold) <= width:
        return text
    while text and get_text_width(text + "...", size, bold) > width:
        text = text[:-1]
    return text.rstrip() + "..."


def wrap_text(text: str, width: float, size: float, bold: bool = False) -> list[str]:
    """Split a text into lines that fit into a width."""
    lines, line = [], ""
    for word in text.split():
        candidate = f"{line} {word}".strip()
        if line and get_text_width(candidate, size, bold) > width:
            lines.append(line)
            candidate = word
        line = fit_text(candidate, width, size, bold)
    return [*lines, line] if line else lines or [""]


class PdfDocument:
    """Collects drawing commands. The origin is the top left corner of a page."""

    def __init__(self, title: str) -> None:
        self.title = title
        self.replaced = 0  # Characters that the font cannot show
        self._pages: list[list[str]] = []

    @property
    def page_count(self) -> int:
        return len(self._pages)

    def add_page(self) -> None:
        self._pages.append([])

    def text(
        self, x: float, y: float, text: str, size: float = 10, bold: bool = False,
        color: Color = (0.1, 0.1, 0.1), page: int = -1,
    ) -> None:  # fmt: skip
        font = "F2" if bold else "F1"
        self._pages[page].append(
            f"BT {_rgb(color)} rg /{font} {size:.1f} Tf {x:.2f} {HEIGHT - y:.2f} Td "
            f"({self._encode(text)}) Tj ET"
        )

    def line(
        self, points: list[tuple[float, float]], color: Color, width: float = 1,
        dashed: bool = False,
    ) -> None:
        path = " ".join(
            f"{x:.2f} {HEIGHT - y:.2f} {'l' if i else 'm'}" for i, (x, y) in enumerate(points)
        )
        dash = "[4 3] 0 d" if dashed else "[] 0 d"
        self._pages[-1].append(f"{_rgb(color)} RG {width:.2f} w 1 j {dash} {path} S")

    def polygon(self, points: list[tuple[float, float]], color: Color) -> None:
        path = " ".join(
            f"{x:.2f} {HEIGHT - y:.2f} {'l' if i else 'm'}" for i, (x, y) in enumerate(points)
        )
        self._pages[-1].append(f"{_rgb(color)} rg {path} h f")

    def rectangle(self, x: float, y: float, width: float, height: float, color: Color) -> None:
        self._pages[-1].append(
            f"{_rgb(color)} rg {x:.2f} {HEIGHT - y - height:.2f} {width:.2f} {height:.2f} re f"
        )

    def _encode(self, text: str) -> str:
        """Return the text for a PDF string. Escaping keeps it from ending the string."""
        encoded = []
        for char in text:
            code = char.encode("cp1252", "ignore")
            if not code:
                self.replaced += 1
                code = b"?"
            value = code[0]
            if char in "()\\":
                encoded.append(f"\\{char}")
            else:
                encoded.append(chr(value) if 32 <= value <= 126 else f"\\{value:03o}")
        return "".join(encoded)

    def to_bytes(self) -> bytes:
        """Return the file: numbered objects, then a table with their positions."""
        count = len(self._pages)
        page_numbers = [6 + 2 * i for i in range(count)]
        fonts = [
            f"<< /Type /Font /Subtype /Type1 /BaseFont /{name} /Encoding /WinAnsiEncoding >>"
            for name in ("Helvetica", "Helvetica-Bold")
        ]
        kids = " ".join(f"{n} 0 R" for n in page_numbers)
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{kids}] /Count {count} >>".encode(),
            fonts[0].encode(), fonts[1].encode(),
            f"<< /Title ({self._encode(self.title)}) >>".encode("ascii"),
        ]  # fmt: skip
        for number, commands in zip(page_numbers, self._pages):
            objects.append(
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {WIDTH:.0f} {HEIGHT:.0f}] /Contents "
                f"{number + 1} 0 R /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>".encode()
            )
            stream = zlib.compress("\n".join(commands).encode("ascii"))
            head = f"<< /Length {len(stream)} /Filter /FlateDecode >>\nstream\n".encode()
            objects.append(head + stream + b"\nendstream")
        output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        positions = []
        for number, content in enumerate(objects, 1):
            positions.append(len(output))
            output += f"{number} 0 obj\n".encode() + content + b"\nendobj\n"
        start = len(output)
        output += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
        output += b"".join(f"{p:010d} 00000 n \n".encode() for p in positions)
        output += (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info 5 0 R >>\n"
            f"startxref\n{start}\n%%EOF\n"
        ).encode()
        return bytes(output)


def _rgb(color: Color) -> str:
    return " ".join(f"{part:.3f}" for part in color)
