"""Build Grimoire's export assets: a placeholder logo (PNG) and the house-style reference.docx.

Run from the project root:  python -m scripts.build_assets
Both files are fictional branding for "Grimoire Pte Ltd" and are safe to commit.
"""

import struct
import subprocess
import zlib
from pathlib import Path

import pypandoc
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
LOGO_PATH = ASSETS_DIR / "logo.png"
REFERENCE_PATH = ASSETS_DIR / "reference.docx"

ORGANISATION = "Grimoire Pte Ltd"
TAGLINE = "Fictional company used for demonstration"

# House fonts: Latin text, Chinese (East Asian) text and Tamil (complex script) text.
# All three ship with Windows, so PDFs never show empty boxes.
LATIN_FONT = "Calibri"
EAST_ASIAN_FONT = "Microsoft YaHei"
COMPLEX_SCRIPT_FONT = "Nirmala UI"
BRAND_COLOUR = RGBColor(0x4B, 0x2E, 0x83)  # Deep purple.
TEXT_COLOUR = RGBColor(0x22, 0x22, 0x22)

LOGO_SIZE = 256
SUPERSAMPLE = 3  # Smooth edges by sampling each pixel 3x3 times.
PURPLE, WHITE, GOLD = (75, 46, 131), (255, 255, 255), (232, 185, 35)


# ---------------------------------------------------------------- logo (pure Python PNG)
def _inside_polygon(x: float, y: float, points: list[tuple[float, float]]) -> bool:
    """Ray-casting test: is point (x, y) inside the polygon?"""
    inside = False
    j = len(points) - 1
    for i, (xi, yi) in enumerate(points):
        xj, yj = points[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _logo_colour(x: float, y: float) -> tuple[int, int, int, int]:
    """Colour of the logo at (x, y) in a 0-1 square: an open book with a gold star on a rounded purple tile."""
    radius = 0.18
    cx, cy = min(max(x, radius), 1 - radius), min(max(y, radius), 1 - radius)
    if (x - cx) ** 2 + (y - cy) ** 2 > radius ** 2:
        return (0, 0, 0, 0)  # Transparent outside the rounded corners.
    left_page = [(0.16, 0.40), (0.48, 0.47), (0.48, 0.82), (0.16, 0.75)]
    right_page = [(0.52, 0.47), (0.84, 0.40), (0.84, 0.75), (0.52, 0.82)]
    star = [(0.50, 0.12), (0.545, 0.245), (0.68, 0.25), (0.57, 0.32), (0.61, 0.45),
            (0.50, 0.37), (0.39, 0.45), (0.43, 0.32), (0.32, 0.25), (0.455, 0.245)]
    if _inside_polygon(x, y, star):
        return (*GOLD, 255)
    if _inside_polygon(x, y, left_page) or _inside_polygon(x, y, right_page):
        return (*WHITE, 255)
    return (*PURPLE, 255)


def build_logo(path: Path) -> None:
    """Draw the logo with anti-aliasing and save it as a PNG (no image library needed)."""
    rows = []
    steps = [(i + 0.5) / SUPERSAMPLE for i in range(SUPERSAMPLE)]
    for py in range(LOGO_SIZE):
        row = bytearray([0])  # PNG filter type 0 for this row.
        for px in range(LOGO_SIZE):
            samples = [_logo_colour((px + dx) / LOGO_SIZE, (py + dy) / LOGO_SIZE) for dy in steps for dx in steps]
            alpha = sum(s[3] for s in samples)
            if alpha == 0:
                row += bytes(4)
                continue
            # Average colour weighted by coverage, so edges blend smoothly.
            colour = [round(sum(s[c] * s[3] for s in samples) / alpha) for c in range(3)]
            row += bytes([*colour, round(alpha / len(samples))])
        rows.append(bytes(row))

    def chunk(kind: bytes, data: bytes) -> bytes:
        """Build one PNG chunk with its length and checksum."""
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", LOGO_SIZE, LOGO_SIZE, 8, 6, 0, 0, 0)  # 8-bit RGBA.
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b"")
    path.write_bytes(png)


# ---------------------------------------------------------------- reference.docx
def _set_fonts(style, size: float | None = None, bold: bool | None = None, colour: RGBColor | None = None) -> None:
    """Set Latin, Chinese and Tamil fonts on a style so every language renders correctly."""
    font = style.font
    font.name = LATIN_FONT
    if size:
        font.size = Pt(size)
    if bold is not None:
        font.bold = bold
    if colour is not None:
        font.color.rgb = colour
    rpr = style.element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.insert(0, fonts)
    for attribute, value in (("w:ascii", LATIN_FONT), ("w:hAnsi", LATIN_FONT),
                             ("w:eastAsia", EAST_ASIAN_FONT), ("w:cs", COMPLEX_SCRIPT_FONT)):
        fonts.set(qn(attribute), value)
    for theme_attribute in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        fonts.attrib.pop(qn(theme_attribute), None)  # Theme fonts would override ours.


def _add_table_borders(document) -> None:
    """Give pandoc's 'Table' style thin grey borders and a shaded header row."""
    style = next((s for s in document.styles if s.name == "Table"), None)
    if style is None:
        return
    tbl_pr = style.element.find(qn("w:tblPr"))
    if tbl_pr is None:
        tbl_pr = OxmlElement("w:tblPr")
        style.element.append(tbl_pr)
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = OxmlElement(f"w:{edge}")
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), "4")
        element.set(qn("w:color"), "A0A0A0")
        borders.append(element)
    tbl_pr.append(borders)
    # Header row: light purple shading.
    header = OxmlElement("w:tblStylePr")
    header.set(qn("w:type"), "firstRow")
    tc_pr = OxmlElement("w:tcPr")
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:fill"), "E9E3F3")
    tc_pr.append(shading)
    header.append(tc_pr)
    style.element.append(header)


def _add_page_number(paragraph) -> None:
    """Add 'Page N' to a paragraph using a Word field, so it updates automatically."""
    paragraph.add_run("Page ")
    for kind, text in (("begin", None), (None, "PAGE"), ("end", None)):
        run = paragraph.add_run()
        if kind:
            field = OxmlElement("w:fldChar")
            field.set(qn("w:fldCharType"), kind)
            run._r.append(field)
        else:
            instruction = OxmlElement("w:instrText")
            instruction.set(qn("xml:space"), "preserve")
            instruction.text = text
            run._r.append(instruction)


def build_reference_docx(path: Path, logo: Path) -> None:
    """Start from pandoc's default reference document and apply Grimoire's house style."""
    pandoc = pypandoc.get_pandoc_path()
    subprocess.run([pandoc, "-o", str(path), "--print-default-data-file", "reference.docx"], check=True)
    document = Document(str(path))

    for name in ("Normal", "Body Text", "First Paragraph", "Compact"):
        if name in [s.name for s in document.styles]:
            _set_fonts(document.styles[name], size=11, colour=TEXT_COLOUR)
    _set_fonts(document.styles["Title"], size=20, bold=True, colour=BRAND_COLOUR)
    for level, size in ((1, 16), (2, 13), (3, 12)):
        _set_fonts(document.styles[f"Heading {level}"], size=size, bold=True, colour=BRAND_COLOUR)
    _add_table_borders(document)

    section = document.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)  # A4.
    for margin in ("left_margin", "right_margin"):
        setattr(section, margin, Cm(2.2))
    section.top_margin, section.bottom_margin = Cm(2.5), Cm(2.2)

    header = section.header.paragraphs[0]
    header.add_run().add_picture(str(logo), width=Cm(1.3))
    title = header.add_run(f"   {ORGANISATION}")
    title.bold, title.font.size, title.font.color.rgb = True, Pt(14), BRAND_COLOUR
    header.add_run(f"\n{TAGLINE}").font.size = Pt(8)

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _add_page_number(footer)
    document.save(str(path))


def main() -> None:
    """Build both assets into the assets/ folder."""
    ASSETS_DIR.mkdir(exist_ok=True)
    build_logo(LOGO_PATH)
    build_reference_docx(REFERENCE_PATH, LOGO_PATH)
    print(f"Built {LOGO_PATH.name} and {REFERENCE_PATH.name} in {ASSETS_DIR}")


if __name__ == "__main__":
    main()
