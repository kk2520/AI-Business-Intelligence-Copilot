"""Lay out a report as a PDF."""

import math

import pandas as pd

from src.pdf_writer import HEIGHT, WIDTH, PdfDocument, fit_text, get_text_width, wrap_text
from src.report import Chart, Metric, Report, Section, Table, format_value

MARGIN = 45.0
INNER = WIDTH - 2 * MARGIN
BOTTOM = HEIGHT - 50
MAX_ROWS = 15
BLUE = (0.145, 0.490, 0.878)  # The same blue and orange as in the app
ORANGE = (0.922, 0.408, 0.204)
LIGHT_ORANGE = (0.988, 0.890, 0.855)
GRAY, LIGHT, BLACK = (0.42, 0.42, 0.42), (0.90, 0.90, 0.90), (0.1, 0.1, 0.1)


def make_pdf(report: Report) -> bytes:
    """Return the report as a PDF file."""
    page = _Layout(PdfDocument(report.title))
    page.write(report.title, 20, bold=True, after=2)
    page.write(f"Created on {report.created.day} {report.created:%B %Y}", 9, color=GRAY, after=8)
    for name, value in report.facts:
        page.write(f"{name}: {value}", 9, after=1)
    page.space(10)
    page.heading("Executive summary")
    for line in report.summary:
        page.write(f"-  {line}", 10.5, after=3)
    for section in report.sections:
        page.section(section)
    if report.left_out:
        page.heading("Not included")
        for line in report.left_out:
            page.write(f"-  {line}", 9.5, after=2)
    if page.pdf.replaced:
        page.write(
            "Some letters are shown as '?', because the font of this PDF only has Western "
            "European letters. The Excel report shows them correctly.", 9, color=GRAY,
        )  # fmt: skip
    for number in range(page.pdf.page_count):
        text = f"Page {number + 1} of {page.pdf.page_count}"
        page.pdf.text(WIDTH - MARGIN - get_text_width(text, 8), HEIGHT - 28, text, 8,
                      color=GRAY, page=number)  # fmt: skip
        page.pdf.text(MARGIN, HEIGHT - 28, fit_text(report.title, 350, 8), 8, color=GRAY, page=number)
    return page.pdf.to_bytes()


class _Layout:
    """Places blocks from top to bottom and starts new pages."""

    def __init__(self, pdf: PdfDocument) -> None:
        self.pdf = pdf
        self.pdf.add_page()
        self.y = MARGIN

    def need(self, height: float) -> None:
        if self.y + height > BOTTOM:
            self.pdf.add_page()
            self.y = MARGIN

    def space(self, height: float) -> None:
        self.y += height

    def write(self, text: str, size: float, bold=False, color=BLACK, after: float = 4) -> None:
        for line in wrap_text(text, INNER, size, bold):
            self.need(size * 1.35)
            self.y += size * 1.35
            self.pdf.text(MARGIN, self.y - size * 0.3, line, size, bold, color)
        self.y += after

    def heading(self, text: str) -> None:
        self.need(70)  # A heading never stands alone at the end of a page.
        self.space(10)
        self.write(text, 14, bold=True, color=BLUE, after=4)

    def section(self, section: Section) -> None:
        self.heading(section.title)
        for text in section.paragraphs:
            self.write(text, 10, after=3)
        if section.metrics:
            self.metrics(section.metrics)
        for chart in section.charts:
            self.chart(chart)
        for table in section.tables:
            self.table(table)

    def metrics(self, metrics: list[Metric]) -> None:
        rows = pd.DataFrame({"Figure": [m.name for m in metrics], "Value": [m.text for m in metrics],
                             "Change": [m.change or "-" for m in metrics],
                             "Calculation": [m.calculation for m in metrics]})  # fmt: skip
        self.table(Table("", rows, {}, ""), right=("Value", "Change"))

    def table(self, table: Table, right: tuple[str, ...] = ()) -> None:
        size, pad = 8.5, 4.0
        rows = table.data.head(MAX_ROWS)
        texts = {c: [format_value(v, table.formats.get(c, "text")) for v in rows[c]] for c in rows}
        widths = _share_width(texts, size, pad)
        if table.title:
            self.need(60)
            self.space(4)
            label = "" if table.status == "Actual" else f" ({table.status.upper()})"
            self.write(table.title + label, 10, bold=True, after=2)

        def draw_row(cells: list[list[str]], bold: bool) -> None:
            height = max(len(c) for c in cells) * size * 1.25 + 4
            if self.y + height > BOTTOM:
                self.need(height)
                if not bold:
                    draw_row(header, True)  # Every page repeats the column names.
            x = MARGIN
            for column, lines in zip(texts, cells):
                is_right = table.formats.get(column, "date") != "date" or column in right
                for i, line in enumerate(lines):
                    left = x + pad
                    if is_right:
                        left = x + widths[column] - pad - get_text_width(line, size, bold)
                    self.pdf.text(left, self.y + size * (1.05 + 1.25 * i) + 1, line, size, bold)
                x += widths[column]
            self.y += height
            self.pdf.line([(MARGIN, self.y), (MARGIN + INNER, self.y)], LIGHT, 0.5)

        header = [wrap_text(c, widths[c] - 2 * pad, size, True) for c in texts]
        draw_row(header, True)
        for i in range(len(rows)):
            draw_row([wrap_text(texts[c][i], widths[c] - 2 * pad, size) for c in texts], False)
        notes = [f"Calculation: {table.calculation}."] if table.calculation else []
        if len(table.data) > MAX_ROWS:
            notes.append(f"The first {MAX_ROWS} of {len(table.data):,} rows; Excel has more.")
        self.space(2)
        self.write(" ".join(notes) or " ", 7.5, color=GRAY, after=6)

    def chart(self, chart: Chart) -> None:
        height = 170.0 if chart.kind == "line" else 22 + 15.0 * len(chart.data)
        self.need(height + 30)
        unit = f" ({chart.unit})" if chart.unit else ""
        self.write(chart.title + unit, 10, bold=True, after=4)
        (self._line_chart if chart.kind == "line" else self._bar_chart)(chart.data, height)
        self.space(10)

    def _bar_chart(self, data: pd.DataFrame, height: float) -> None:
        label_width, value_width = 150.0, 65.0
        largest = max(data["value"].abs().max(), 1e-9)
        room = INNER - label_width - value_width
        for row in data.itertuples():
            width = max(0.0, row.value) / largest * room
            self.pdf.text(MARGIN, self.y + 10, fit_text(str(row.label), label_width - 8, 8.5), 8.5)
            self.pdf.rectangle(MARGIN + label_width, self.y + 2, max(width, 0.5), 10, BLUE)
            self.pdf.text(MARGIN + label_width + width + 5, self.y + 10, _shorten(row.value), 8.5)
            self.y += 15

    def _line_chart(self, data: pd.DataFrame, height: float) -> None:
        data = data.dropna(subset=["value"]).reset_index(drop=True)
        if len(data) < 2:
            return
        columns = [c for c in ("value", "low", "high") if c in data]
        low = min(0.0, float(data[columns].min().min()))
        ticks = _choose_ticks(low, float(data[columns].max().max()))
        left, top, width = MARGIN + 42, self.y, INNER - 50
        bottom = top + height - 18
        first, last = data["label"].iloc[0], data["label"].iloc[-1]
        span = (last - first) / pd.Timedelta(days=1)

        def place(label, value) -> tuple[float, float]:
            x = left + (label - first) / pd.Timedelta(days=1) / span * width
            return x, bottom - (value - ticks[0]) / (ticks[-1] - ticks[0]) * (bottom - top)

        for tick in ticks:
            y = place(first, tick)[1]
            self.pdf.line([(left, y), (left + width, y)], LIGHT, 0.5)
            text = _shorten(tick)
            self.pdf.text(left - 5 - get_text_width(text, 7.5), y + 2.5, text, 7.5, color=GRAY)
        is_estimate = data.get("is_estimate", pd.Series(False, index=data.index)).astype(bool)
        actual, future = data[~is_estimate], data[is_estimate]
        if len(future):
            # The estimate starts at the last actual value.
            start = place(actual["label"].iloc[-1], actual["value"].iloc[-1])
            band = [place(r.label, r.high) for r in future.itertuples()]
            band += [place(r.label, r.low) for r in future.iloc[::-1].itertuples()]
            self.pdf.polygon([start, *band], LIGHT_ORANGE)
            points = [start, *(place(r.label, r.value) for r in future.itertuples())]
            self.pdf.line(points, ORANGE, 1.5, dashed=True)
            self.pdf.text(left + width - 185, top - 4, "Blue: actual", 8, color=BLUE)
            self.pdf.text(left + width - 130, top - 4, "Orange: estimate and likely range", 8,
                          color=ORANGE)  # fmt: skip
        self.pdf.line([place(r.label, r.value) for r in actual.itertuples()], BLUE, 1.5)
        for i in sorted({round(k * (len(data) - 1) / 5) for k in range(6)}):
            label = data["label"].iloc[i]
            text = f"{label.day} {label:%b %y}"
            x = place(label, ticks[0])[0] - get_text_width(text, 7.5) / 2
            self.pdf.text(min(x, WIDTH - MARGIN - 32), bottom + 12, text, 7.5, color=GRAY)
        self.y += height


def _share_width(texts: dict[str, list[str]], size: float, pad: float) -> dict[str, float]:
    """Give short columns the width they need and divide the rest over long texts."""
    wanted = {}
    for column, values in texts.items():
        header = max(get_text_width(w, size, True) for w in column.split() or [""])
        longest = max([get_text_width(v, size) for v in values] or [0])
        wanted[column] = max(header, longest) + 2 * pad + 1
    if sum(wanted.values()) <= INNER:
        extra = (INNER - sum(wanted.values())) / len(wanted)
        return {c: w + extra for c, w in wanted.items()}
    limit = INNER / len(wanted)
    short = {c: w for c, w in wanted.items() if w <= limit}
    long = {c: w for c, w in wanted.items() if w > limit}
    left = INNER - sum(short.values())
    return {c: short[c] if c in short else left * long[c] / sum(long.values()) for c in wanted}


def _choose_ticks(low: float, high: float) -> list[float]:
    """Return four to seven round numbers that cover the values."""
    rough = (high - low or 1) / 4
    power = 10 ** math.floor(math.log10(rough))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= rough)
    first, last = math.floor(low / step), math.ceil(high / step)
    return [n * step for n in range(first, max(last, first + 1) + 1)]


def _shorten(value: float) -> str:
    for size, letter in ((1e9, "bn"), (1e6, "M"), (1e3, "k")):
        if abs(value) >= size:
            return f"{value / size:,.2f}".rstrip("0").rstrip(".") + letter
    return f"{value:,.0f}" if abs(value) >= 10 or value == int(value) else f"{value:,.2f}"
