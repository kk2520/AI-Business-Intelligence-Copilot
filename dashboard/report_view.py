"""The Executive reports page: choose, preview and download a report."""

import re

import pandas as pd
import plotly.express as px
import streamlit as st

from dashboard.auth_view import write_audit
from dashboard.chart_style import CHART_COLOR, SECOND_COLOR, style_chart
from dashboard.kpi_view import escape
from dashboard.selection import Source, choose_selection
from src import report as reports
from src.report import SECTIONS, Chart, Report, ReportInput, Section, Table
from src.report_excel import make_excel
from src.report_pdf import make_pdf

EXCEL_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PREVIEW_ROWS = 15


def show_reports(source: Source) -> None:
    selection = choose_selection(source)
    if selection is None:
        return
    with st.container(key="card_report_settings"):
        st.subheader("Content")
        title = st.text_input("Title", "Executive report", max_chars=80, key="report_title")
        chosen = st.multiselect(
            "Sections", list(SECTIONS), list(SECTIONS), format_func=SECTIONS.get,
            key="report_sections",
        )  # fmt: skip
        left, right = st.columns(2, vertical_alignment="center")
        ahead = left.number_input("Periods to forecast", 1, 12, 3, key="report_ahead")
        show_ids = right.checkbox(
            "Include the IDs of the largest customers", key="report_ids",
            help="Customer IDs are personal data. Only include them if every reader may see them.",
        )  # fmt: skip
        st.caption("The report uses the filters above and compares with the chosen earlier period.")
        # A report is only shown for the settings it was made with.
        settings = (
            source.version, selection.roles, selection.currency, selection.describe(),
            selection.earlier_dates, title, tuple(chosen), ahead, show_ids,
        )  # fmt: skip
        if st.button("Create report", type="primary", disabled=not (chosen and title.strip())):
            with st.spinner("Calculating the report..."):
                made = reports.build_report(
                    get_input(selection), title.strip(), chosen, None, int(ahead), show_ids
                )
                files = (make_pdf(made), make_excel(made))
            write_audit("report created", f"{len(chosen)} sections")
            st.session_state["report"] = (settings, made, files)
    saved = st.session_state.get("report")
    if saved is None:
        return
    if saved[0] != settings:
        st.info("The settings or the data changed. Create the report again to update it.")
        return
    _, made, (pdf, excel) = saved
    name = re.sub(r"[^A-Za-z0-9]+", "_", made.title).strip("_").lower() or "report"
    st.success("The report is ready. The preview below has the same content.")
    left, right = st.columns(2)
    left.download_button("Download PDF", pdf, f"{name}.pdf", "application/pdf", width="stretch")
    right.download_button("Download Excel", excel, f"{name}.xlsx", EXCEL_TYPE, width="stretch")
    show_preview(made)


def get_input(selection) -> ReportInput:
    source = selection.source
    filters = "; ".join(f"{c}: {', '.join(v)}" for c, v in selection.filters.values.items() if v)
    return ReportInput(
        source.name, source.data, selection.selected, selection.roles, selection.currency,
        selection.dates, selection.earlier, selection.earlier_dates,
        selection.undated if selection.dates else None, filters, source.changes,
    )  # fmt: skip


# --------------------------------------------------------------------------
# Preview: the same content as in the files
# --------------------------------------------------------------------------


def show_preview(made: Report) -> None:
    with st.container(key="card_report_summary"):
        st.header(escape(made.title))
        st.caption(" | ".join(f"**{name}:** {escape(value)}" for name, value in made.facts))
        st.subheader("Executive summary")
        st.markdown("\n".join(f"- {escape(line)}" for line in made.summary))
    for section in made.sections:
        with st.container(key=f"card_report_{section.key}"):
            show_section(section)
    if made.left_out:
        with st.container(key="card_report_left_out"):
            st.subheader("Not included")
            st.markdown("\n".join(f"- {escape(line)}" for line in made.left_out))


def show_section(section: Section) -> None:
    st.subheader(section.title)
    for text in section.paragraphs:
        st.write(escape(text))
    if section.metrics:
        st.dataframe(
            pd.DataFrame(
                [(m.name, m.text, m.change or "-", m.calculation) for m in section.metrics],
                columns=["Figure", "Value", "Change", "Calculation"],
            ),
            width="stretch", hide_index=True,
        )  # fmt: skip
    for position, chart in enumerate(section.charts):
        show_chart(chart, f"report-{section.key}-{position}")
    for table in section.tables:
        show_report_table(table)


def show_chart(chart: Chart, key: str) -> None:
    unit = f" ({chart.unit})" if chart.unit else ""
    if chart.kind == "line":
        data = chart.data
        kind = data.get("is_estimate", pd.Series(False, index=data.index)).map(
            {True: "Estimate", False: "Actual"}
        )
        drawing = px.line(data.assign(Kind=kind), x="label", y="value", color="Kind",
                          labels={"label": "", "value": chart.unit},
                          color_discrete_map={"Actual": CHART_COLOR, "Estimate": SECOND_COLOR})  # fmt: skip
        drawing.update_layout(showlegend=kind.nunique() > 1, legend_title="")
        drawing.update_yaxes(rangemode="tozero")
    else:
        drawing = px.bar(chart.data, x="value", y="label", orientation="h",
                         labels={"label": "", "value": chart.unit},
                         color_discrete_sequence=[CHART_COLOR])  # fmt: skip
        drawing.update_yaxes(type="category", autorange="reversed")
    st.write(f"**{escape(chart.title + unit)}**")
    st.plotly_chart(style_chart(drawing, 320), width="stretch", key=key, alt=chart.title)


def show_report_table(table: Table) -> None:
    status = "" if table.status == "Actual" else f" ({table.status.lower()})"
    st.write(f"**{escape(table.title)}{status}**")
    rows = table.data.head(PREVIEW_ROWS)
    shown = {
        c: [reports.format_value(v, table.formats.get(c, "text")) for v in rows[c]] for c in rows
    }
    st.dataframe(pd.DataFrame(shown), width="stretch", hide_index=True)
    note = f"Calculation: {escape(table.calculation)}."
    if len(table.data) > PREVIEW_ROWS:
        note += f" The first {PREVIEW_ROWS} of {len(table.data):,} rows; the Excel file has more."
    st.caption(note)
