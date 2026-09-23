"""Calendar sidebar component for the dashboard."""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from urllib.parse import quote

import streamlit as st


_CALENDAR_CSS = """
<style>
/* Reduce sidebar internal padding so calendar fits all 7 columns */
[data-testid="stSidebarUserContent"] {
    padding-left: 12px !important;
    padding-right: 12px !important;
}
[data-testid="stSidebarUserContent"] > div {
    padding-left: 4px !important;
    padding-right: 4px !important;
}

/* Calendar container */
.cal-month {
    margin: 0 0 12px 0;
    overflow: hidden;
}

/* Month header link */
.cal-month-header {
    display: block;
    text-align: center;
    font-size: 15px;
    font-weight: 700;
    padding: 6px 0;
    margin-bottom: 4px;
    border-radius: 8px;
    text-decoration: none;
    color: inherit;
    transition: background 0.15s;
}
.cal-month-header:hover { background: rgba(128,128,128,0.15); }
.cal-month-header.selected {
    background: #ff4b4b;
    color: white;
}

/* Calendar grid table */
.cal-grid {
    width: 100%;
    border-collapse: collapse;
    table-layout: fixed;
    font-size: 13px;
}
.cal-grid th {
    text-align: center;
    font-weight: 400;
    color: #888;
    padding: 2px 0;
    font-size: 11px;
}
.cal-grid td {
    text-align: center;
    padding: 1px 0;
    height: 30px;
    vertical-align: middle;
}

/* Day cell inner element */
.cal-day {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 26px;
    height: 26px;
    border-radius: 6px;
    font-size: 12px;
    line-height: 1;
    white-space: nowrap;
}

/* Day without data: gray, not clickable */
.cal-day.no-data {
    color: #999;
}

/* Day with data: clickable blue */
.cal-day.has-data {
    background: #e8edf3;
    color: #333;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.15s, transform 0.1s;
}
.cal-day.has-data:hover {
    background: #d0d8e8;
    transform: scale(1.1);
}

/* Today marker: green ring */
.cal-day.today {
    box-shadow: 0 0 0 2px #22c55e;
}

/* Selected day: gold background */
.cal-day.selected {
    background: #ff4b4b !important;
    color: white !important;
    font-weight: 700;
    box-shadow: none;
}
.cal-day.selected.today {
    box-shadow: 0 0 0 2px #22c55e;
}

/* Clickable link wrapper */
a.cal-day-link {
    text-decoration: none;
    color: inherit;
}
a.cal-day-link:hover { text-decoration: none; }

/* Divider between months */
.cal-divider {
    border: none;
    border-top: 1px solid rgba(128,128,128,0.2);
    margin: 8px 0;
}
</style>
"""


def _build_month_html(
    year: int,
    month: int,
    expense_days: dict[str, float],
    sel_mode: str,
    sel_year: int,
    sel_month: int,
    sel_day: int,
    extra_qs: str = "",
) -> str:
    """Build HTML for a single month calendar grid."""
    today = date.today()

    is_month_selected = (sel_mode == "month" and sel_year == year and sel_month == month)
    month_label = f"{year}年{month}月"

    # Month header: clicking selects the whole month
    header_cls = "cal-month-header selected" if is_month_selected else "cal-month-header"
    month_url = f"?mode=month&y={year}&m={month}{extra_qs}"
    html = f'<div class="cal-month">'
    html += f'<a href="{month_url}" target="_self" class="{header_cls}">{month_label}</a>'

    # Calendar table
    html += '<table class="cal-grid"><tr>'
    for wd in ["日", "一", "二", "三", "四", "五", "六"]:
        html += f"<th>{wd}</th>"
    html += "</tr>"

    cal = calendar.Calendar(firstweekday=6)  # Sunday first
    for week in cal.monthdayscalendar(year, month):
        html += "<tr>"
        for day in week:
            if day == 0:
                html += "<td></td>"
                continue

            day_str = f"{year}-{month:02d}-{day:02d}"
            has_expense = day_str in expense_days
            is_today = (year == today.year and month == today.month and day == today.day)
            is_selected = (
                sel_mode == "day"
                and sel_year == year
                and sel_month == month
                and sel_day == day
            )

            # Build CSS classes
            classes = ["cal-day"]
            if has_expense:
                classes.append("has-data")
            else:
                classes.append("no-data")
            if is_today:
                classes.append("today")
            if is_selected:
                classes.append("selected")

            cls_str = " ".join(classes)

            if has_expense:
                day_url = f"?mode=day&y={year}&m={month}&d={day}{extra_qs}"
                html += f'<td><a href="{day_url}" target="_self" class="cal-day-link"><span class="{cls_str}">{day}</span></a></td>'
            else:
                html += f'<td><span class="{cls_str}">{day}</span></td>'

        html += "</tr>"

    html += "</table>"
    html += '<hr class="cal-divider">'
    html += "</div>"
    return html


def render_calendar_sidebar(expense_days: dict[str, float], available_months: list[str]) -> dict:
    """Render calendar sidebar and return selection info.

    Args:
        expense_days: dict mapping 'YYYY-MM-DD' -> total expense amount
        available_months: list of 'YYYY-MM' strings in descending order

    Returns:
        dict with keys: selection_mode, start_date, end_date, label
    """
    today = date.today()

    # Inject CSS once
    st.sidebar.markdown(_CALENDAR_CSS, unsafe_allow_html=True)
    st.sidebar.markdown("### 📅 日历")

    if not available_months:
        st.sidebar.info("暂无数据")
        return {
            "selection_mode": "month",
            "start_date": today.replace(day=1).isoformat(),
            "end_date": today.isoformat() + "T23:59:59",
            "label": "无数据",
        }

    # Read selection from query params (set by calendar link clicks)
    params = st.query_params
    mode = params.get("mode", "day")
    sel_year = int(params.get("y", today.year))
    sel_month = int(params.get("m", today.month))
    sel_day = int(params.get("d", today.day))

    # Carry every other filter (sort, search, toggles…) through calendar links,
    # otherwise picking a date would reset them.
    extra_qs = "".join(
        f"&{quote(str(k), safe='')}={quote(str(v), safe='')}"
        for k, v in params.to_dict().items()
        if k not in {"mode", "y", "m", "d"}
    )

    # Render each month
    for month_str in available_months:
        year, month = map(int, month_str.split("-"))
        month_html = _build_month_html(
            year, month, expense_days,
            sel_mode=mode, sel_year=sel_year, sel_month=sel_month, sel_day=sel_day,
            extra_qs=extra_qs,
        )
        st.sidebar.markdown(month_html, unsafe_allow_html=True)

    # Build return value
    if mode == "day":
        try:
            sel_date = date(sel_year, sel_month, sel_day)
        except ValueError:
            sel_date = today
        return {
            "selection_mode": "day",
            "start_date": sel_date.isoformat(),
            "end_date": sel_date.isoformat() + "T23:59:59",
            "label": f"{sel_date.year}年{sel_date.month}月{sel_date.day}日",
        }
    else:
        first_day = date(sel_year, sel_month, 1)
        if sel_month == 12:
            last_day = date(sel_year + 1, 1, 1) - timedelta(days=1)
        else:
            last_day = date(sel_year, sel_month + 1, 1) - timedelta(days=1)
        return {
            "selection_mode": "month",
            "start_date": first_day.isoformat(),
            "end_date": last_day.isoformat() + "T23:59:59",
            "label": f"{sel_year}年{sel_month}月",
        }
