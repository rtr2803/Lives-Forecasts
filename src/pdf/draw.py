"""Drawing kit: palette, fonts, a paged canvas and a table that wraps and measures every cell."""
from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph

from ..config import ROOT

CANVAS, PANEL, RAISED, LINE = "#0B0E14", "#131822", "#1B2230", "#2A3344"
AMBER, TEXT, MUTED = "#F59E0B", "#E6EAF2", "#98A3B8"
GREEN, RED, VIOLET, GREY = "#10B981", "#F0506E", "#A78BFA", "#7C879C"
TINT = {GREEN: "#0E2F2A", RED: "#35182A", VIOLET: "#262244", GREY: "#1E2533", AMBER: "#33270F"}

PAGE_W, PAGE_H, MARGIN = 842, 595, 24
WIDTH = PAGE_W - 2 * MARGIN
TOP, BOTTOM = PAGE_H - 58, 34            # body area, below the header bar and above the footer

SANS, SEMI, BOLD, MONO, MONO_B = "Sans", "Sans-Semi", "Sans-Bold", "Mono", "Mono-Bold"
_FILES = {SANS: "IBMPlexSansCondensed-Regular", SEMI: "IBMPlexSansCondensed-SemiBold", BOLD: "IBMPlexSansCondensed-Bold",
          MONO: "IBMPlexMono-Regular", MONO_B: "IBMPlexMono-Bold"}


def register_fonts(folder: Path = ROOT / "assets" / "fonts") -> None:
    for name, file in _FILES.items():
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(folder / f"{file}.ttf")))


def para(text: str, size: float = 8, color: str = TEXT, font: str = SANS, lead: float = 1.28, align: int = 0, raw: bool = False) -> Paragraph:
    """Wrapped text. `raw` allows inline markup; otherwise the text is escaped."""
    style = ParagraphStyle("p", fontName=font, fontSize=size, leading=size * lead, textColor=HexColor(color), alignment=align, splitLongWords=1)
    return Paragraph(text if raw else escape(text), style)


def span(text: str, color: str | None = None, font: str | None = None, size: float | None = None) -> str:
    attrs = "".join(f' {k}="{v}"' for k, v in (("color", color), ("name", font), ("size", size)) if v)
    return f"<font{attrs}>{escape(text)}</font>"


class Doc:
    def __init__(self, path, header, footer, title: str):
        self.c = Canvas(str(path), pagesize=(PAGE_W, PAGE_H), pageCompression=1)
        self.c.setTitle(title)
        self.c.setAuthor("OPHANIM TRADES")
        self.c.setSubject("Macro research briefing. Not financial advice.")
        self.header, self.footer, self.page, self.y = header, footer, 0, TOP
        self.new_page()

    # paging
    def new_page(self):
        if self.page:
            self.c.showPage()
        self.page += 1
        self.rect(0, 0, PAGE_W, PAGE_H, CANVAS)
        self.header(self)
        self.footer(self)
        self.y = TOP

    def need(self, height: float) -> bool:
        """Start a new page if `height` does not fit. True when a page was added."""
        if self.y - height < BOTTOM:
            self.new_page()
            return True
        return False

    def save(self) -> int:
        self.c.save()
        return self.page

    # primitives (y is measured from the page bottom)
    def rect(self, x, y, w, h, fill=None, stroke=None, r=0, lw=0.6):
        if fill:
            self.c.setFillColor(HexColor(fill))
        if stroke:
            self.c.setStrokeColor(HexColor(stroke))
            self.c.setLineWidth(lw)
        if r:
            self.c.roundRect(x, y, w, h, r, fill=int(bool(fill)), stroke=int(bool(stroke)))
        else:
            self.c.rect(x, y, w, h, fill=int(bool(fill)), stroke=int(bool(stroke)))

    def line(self, x1, y1, x2, y2, color=LINE, lw=0.6):
        self.c.setStrokeColor(HexColor(color))
        self.c.setLineWidth(lw)
        self.c.line(x1, y1, x2, y2)

    def text(self, x, y, value, size=8, color=TEXT, font=SANS, align="l", max_w=None):
        """One line. Shrinks down to 75% to fit max_w, and refuses to draw anything that would still overflow."""
        width = pdfmetrics.stringWidth(value, font, size)
        if max_w and width > max_w:
            smaller = size * max_w / width
            if smaller < size * 0.75:
                raise ValueError(f"text does not fit {max_w:.0f}pt: {value!r}")
            size, width = smaller, max_w
        self.c.setFillColor(HexColor(color))
        self.c.setFont(font, size)
        self.c.drawString(x - (width if align == "r" else width / 2 if align == "c" else 0), y, value)
        return width

    def block(self, p: Paragraph, x, top, w) -> float:
        """Draw a paragraph with its top edge at `top`; returns its height."""
        _, h = p.wrap(w, 10_000)
        p.drawOn(self.c, x, top - h)
        return h

    def mark(self, x, y, kind: str, size=5.0):
        """Direction marks are drawn, because the font has no triangles. (x, y) is the lower-left corner."""
        color = TAG[kind]
        self.c.setFillColor(HexColor(color))
        p = self.c.beginPath()
        if kind == "Bullish":
            pts = [(0, 0), (size, 0), (size / 2, size)]
        elif kind == "Bearish":
            pts = [(0, size), (size, size), (size / 2, 0)]
        elif kind == "Volatility-Event":
            pts = [(size / 2, 0), (size, size / 2), (size / 2, size), (0, size / 2)]
        else:
            pts = [(0, size * .32), (size, size * .32), (size, size * .68), (0, size * .68)]
        p.moveTo(x + pts[0][0], y + pts[0][1])
        for px, py in pts[1:]:
            p.lineTo(x + px, y + py)
        p.close()
        self.c.drawPath(p, fill=1, stroke=0)

    def tag(self, x, y, label, color, size=7.2, pad=5, h=12, w=None):
        """Filled label; (x, y) is the lower-left corner. Returns its width."""
        width = w or pdfmetrics.stringWidth(label, SEMI, size) + 2 * pad
        self.rect(x, y, width, h, TINT[color], None, 2)
        self.text(x + width / 2, y + (h - size * 0.7) / 2, label, size, color, SEMI, "c")
        return width

    def section(self, number: str, title: str, note: str = "", room: float = 90):
        self.need(26 + room)
        self.y -= 14
        x = MARGIN + self.text(MARGIN, self.y, number, 12, AMBER, MONO_B) + 8
        x += self.text(x, self.y, title, 13, TEXT, BOLD) + 10
        if note:
            self.text(PAGE_W - MARGIN, self.y, note, 7.6, MUTED, SANS, "r", PAGE_W - MARGIN - x)
        self.y -= 8

    def panel(self, x, top, w, h, title=None):
        self.rect(x, top - h, w, h, PANEL, None, 3)
        if title:
            self.text(x + 9, top - 14, title, 8.4, AMBER, SEMI, max_w=w - 18)


TAG = {"Bullish": GREEN, "Bearish": RED, "Neutral": GREY, "Volatility-Event": VIOLET, "Unavailable": GREY}


class Table:
    """Rows are lists of cells: a Paragraph, or (height, draw(doc, x, top, w)) for custom drawing."""

    def __init__(self, doc: Doc, widths: list[float], heads: list[str], x: float = MARGIN, pad: float = 5, right: int = 0):
        self.doc, self.widths, self.heads, self.x, self.pad = doc, widths, heads, x, pad
        self.head_h, self.odd, self.right = 15, False, right          # `right`: how many trailing columns are right-aligned

    def head(self):
        d, x = self.doc, self.x
        d.rect(self.x, d.y - self.head_h, sum(self.widths), self.head_h, RAISED)
        for i, (w, label) in enumerate(zip(self.widths, self.heads)):
            end = i >= len(self.heads) - self.right
            d.text(x + (w - self.pad if end else self.pad), d.y - 10.3, label, 7.2, AMBER, SEMI, "r" if end else "l", w - 2 * self.pad + 2)
            x += w
        d.y -= self.head_h

    def _height(self, row):
        heights = [c[0] if isinstance(c, tuple) else c.wrap(w - 2 * self.pad, 10_000)[1] for c, w in zip(row, self.widths)]
        return max(heights) + 7

    def group(self, head, rows: list, tail):
        """Title row, body rows and closing note, kept on one page whenever they fit on one."""
        inner = sum(self.widths) - 2 * self.pad
        total = head[0] + 7 + sum(map(self._height, rows)) + tail.wrap(inner, 10_000)[1] + 7
        if total < TOP - BOTTOM - self.head_h and self.doc.need(total):
            self.head()
        self.full(head, keep=30)
        for i, row in enumerate(rows):
            self.row(row, keep=tail.wrap(inner, 10_000)[1] + 7 if i == len(rows) - 1 else 0)
        self.full(tail, color="#0F141D")

    def row(self, cells, keep: float = 0, band: str | None = None):
        d, h = self.doc, self._height(cells)
        if d.need(h + keep):
            self.head()
        self.odd = not self.odd
        d.rect(self.x, d.y - h, sum(self.widths), h, band or (PANEL if self.odd else "#10151E"))
        x = self.x
        for cell, w in zip(cells, self.widths):
            if isinstance(cell, tuple):
                cell[1](d, x + self.pad, d.y - 3.5, w - 2 * self.pad)
            else:
                d.block(cell, x + self.pad, d.y - 3, w - 2 * self.pad)
            x += w
        d.y -= h

    def full(self, cell, color=RAISED, keep: float = 0):
        """A row that spans every column."""
        d, w = self.doc, sum(self.widths)
        h = (cell[0] if isinstance(cell, tuple) else cell.wrap(w - 2 * self.pad, 10_000)[1]) + 7
        if d.need(h + keep):
            self.head()
        d.rect(self.x, d.y - h, w, h, color)
        if isinstance(cell, tuple):
            cell[1](d, self.x + self.pad, d.y - 3.5, w - 2 * self.pad)
        else:
            d.block(cell, self.x + self.pad, d.y - 3, w - 2 * self.pad)
        d.y -= h
        self.odd = False
