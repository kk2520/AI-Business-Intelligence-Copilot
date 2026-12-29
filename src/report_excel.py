"""Write a report as an Excel workbook with real numbers and native charts."""

from io import BytesIO

import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from src.report import Chart, Report, Section, Table

MAX_ROWS = 5_000
_FORMATS = {"money": "#,##0.00", "number": "#,##0", "percent": "0.0%", "date": "d mmm yyyy"}
_HEADER = PatternFill("solid", fgColor="257DE0")
_ESTIMATE = PatternFill("solid", fgColor="FCE3DA")


def make_excel(report: Report) -> bytes:
    """Return the workbook: a summary, one sheet for each section and the chart data."""
    book = Workbook()
    sheet = book.active
    sheet.title = "Summary"
    _write(sheet, 1, 1, report.title, Font(bold=True, size=16))
    _write(sheet, 2, 1, "Created on")
    _write(sheet, 2, 2, pd.Timestamp(report.created), number_format=_FORMATS["date"])
    row = 3
    for name, value in report.facts:
        _write(sheet, row, 1, name)
        _write(sheet, row, 2, value)
        row += 1
    row += 1
    for title, lines in (("Executive summary", report.summary), ("Not included", report.left_out)):
        if lines:
            _write(sheet, row, 1, title, Font(bold=True, size=13))
            for line in lines:
                row += 1
                _write(sheet, row, 1, line)
            row += 2
    sheet.column_dimensions["A"].width = 24
    sheet.column_dimensions["B"].width = 60
    for section in report.sections:
        _write_section(book.create_sheet(_get_sheet_name(section)), section)
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def _get_sheet_name(section: Section) -> str:
    return section.title.split(",")[0][:31]


def _write_section(sheet: Worksheet, section: Section) -> None:
    _write(sheet, 1, 1, section.title, Font(bold=True, size=14))
    row = 2
    for text in section.paragraphs:
        _write(sheet, row, 1, text)
        row += 1
    row += 1
    if section.metrics:
        data = pd.DataFrame(
            [(m.name, m.value, m.change, "Actual", m.calculation) for m in section.metrics],
            columns=["Figure", "Value", "Change", "Status", "Calculation"],
        )
        first = row + 1
        row = _write_table(sheet, row, Table("", data, {"Value": "money"}, ""))
        for offset, metric in enumerate(section.metrics):
            if metric.text.endswith("%"):
                sheet.cell(first + offset, 2).number_format = _FORMATS["percent"]
    for table in section.tables:
        row = _write_table(sheet, row, table)
    # Charts stand to the right of the tables, next to the numbers they show.
    column = (sheet.max_column or 1) + 2
    for position, chart in enumerate(section.charts):
        _add_chart(sheet, chart, column, 1 + position * 24)
    _set_widths(sheet, column)


def _write_table(sheet: Worksheet, row: int, table: Table) -> int:
    """Write a table and return the next free row."""
    if table.title:
        _write(sheet, row, 1, f"{table.title} ({table.status.lower()})", Font(bold=True, size=12))
        row += 1
    if table.calculation:
        _write(sheet, row, 1, f"Calculation: {table.calculation}", Font(italic=True, color="666666"))
        row += 1
    for column, name in enumerate(table.data.columns, 1):
        cell = _write(sheet, row, column, name, Font(bold=True, color="FFFFFF"))
        cell.fill = _HEADER
    shown = table.data.head(MAX_ROWS)
    for values in shown.itertuples(index=False):
        row += 1
        for column, (name, value) in enumerate(zip(table.data.columns, values), 1):
            kind = table.formats.get(name, "text")
            cell = _write(sheet, row, column, value, number_format=_FORMATS.get(kind))
            if table.status == "Estimated":
                cell.fill = _ESTIMATE
    if len(table.data) > MAX_ROWS:
        row += 1
        _write(sheet, row, 1, f"Only the first {MAX_ROWS:,} of {len(table.data):,} rows are included.")
    return row + 2


def _write(sheet, row, column, value, font=None, number_format=None):
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        value = None
    elif isinstance(value, pd.Timestamp):
        value = value.to_pydatetime()
    elif hasattr(value, "item"):
        value = value.item()  # NumPy numbers become Python numbers.
    if isinstance(value, str):
        # Control characters would make the file unreadable.
        value = "".join(c for c in value if c >= " " or c in "\n\t")[:32_000]
    cell = sheet.cell(row, column, value)
    if isinstance(value, str):
        # A product called "=HYPERLINK(...)" must stay text and never run as a formula.
        cell.data_type = "s"
        cell.alignment = Alignment(vertical="top")
    if font:
        cell.font = font
    if number_format:
        cell.number_format = number_format
    return cell


def _add_chart(sheet: Worksheet, chart: Chart, column: int, row: int) -> None:
    """Write the chart data and a native chart beside it."""
    data = chart.data.head(400)
    has_estimate = "is_estimate" in data and data["is_estimate"].any()
    _write(sheet, row, column, "Period" if chart.kind == "line" else "Item")
    _write(sheet, row, column + 1, "Actual")
    if has_estimate:
        _write(sheet, row, column + 2, "Estimate")
    for offset, item in enumerate(data.to_dict("records"), 1):
        _write(sheet, row + offset, column, item["label"], number_format=_FORMATS["date"]
               if chart.kind == "line" else None)  # fmt: skip
        is_estimate = has_estimate and item["is_estimate"]
        _write(sheet, row + offset, column + (2 if is_estimate else 1), item["value"],
               number_format=_FORMATS["money"])  # fmt: skip
    if chart.kind == "line":
        drawing = LineChart()
        drawing.x_axis.number_format = "mmm yy"
    else:
        drawing = BarChart()
        drawing.type = "bar"
        drawing.x_axis.scaling.orientation = "maxMin"  # The largest item on top
    last = row + len(data)
    width = 2 if has_estimate else 1
    drawing.add_data(
        Reference(sheet, min_col=column + 1, max_col=column + width, min_row=row, max_row=last),
        titles_from_data=True,
    )
    drawing.set_categories(Reference(sheet, min_col=column, min_row=row + 1, max_row=last))
    for series, color in zip(drawing.series, ("257DE0", "EB6834")):
        if chart.kind == "line":
            series.graphicalProperties.line.solidFill = color
            series.smooth = False
        else:
            series.graphicalProperties.solidFill = color
    drawing.title = chart.title
    drawing.title.overlay = False
    if chart.unit:
        drawing.y_axis.title = chart.unit
        drawing.y_axis.title.overlay = False
    drawing.y_axis.number_format = "#,##0"
    if not has_estimate:
        drawing.legend = None
    # Without this, newer Excel versions hide the axes.
    drawing.x_axis.delete = drawing.y_axis.delete = False
    drawing.width, drawing.height = 22, 11
    sheet.add_chart(drawing, f"{get_column_letter(column + 4)}{row}")


def _set_widths(sheet: Worksheet, last_column: int) -> None:
    for column in range(1, last_column + 3):
        longest = 0
        for (cell,) in sheet.iter_rows(min_col=column, max_col=column, max_row=60):
            # Sentences in the first column may run over the empty cells beside them.
            if cell.value is not None and not (column == 1 and len(str(cell.value)) > 45):
                shown = f"{cell.value:,.2f}" if isinstance(cell.value, float) else str(cell.value)[:11 if hasattr(cell.value, "year") else 60]  # fmt: skip
                longest = max(longest, len(shown))
        sheet.column_dimensions[get_column_letter(column)].width = min(max(longest + 3, 10), 60)
