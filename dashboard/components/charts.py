"""Plotly chart wrappers for the dashboard."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go


def category_donut(df: pd.DataFrame, title: str = "支出分类") -> go.Figure:
    """Create a donut/pie chart of category breakdown."""
    if df.empty:
        return _empty_figure("暂无数据")
    fig = go.Figure(data=[go.Pie(
        labels=df["category"].tolist(),
        values=df["total"].tolist(),
        hole=0.4,
        textposition="inside",
        textinfo="percent+label",
    )])
    fig.update_layout(
        title=title,
        margin=dict(t=40, b=20, l=20, r=20),
        template="plotly",
    )
    return fig


def daily_bar(
    df: pd.DataFrame,
    title: str = "每日支出",
    expense_only: bool = True,
    date_range: tuple | None = None,
    bar_color: str | None = None,
) -> go.Figure:
    """Create a bar chart of daily spending."""
    if df.empty:
        fig = _empty_figure("暂无数据")
        if date_range:
            fig.update_layout(xaxis=dict(visible=True, range=list(date_range)))
        return fig
    fig = go.Figure()
    one_day_ms = 86400000  # 1 day in milliseconds
    fig.add_trace(go.Bar(
        x=df["date"], y=df["expense"], name="支出",
        marker_color=bar_color or "#ef4444",
        width=one_day_ms * 0.8,
    ))
    if not expense_only and "income" in df.columns:
        fig.add_trace(go.Bar(
            x=df["date"], y=df["income"], name="收入",
            marker_color="#22c55e",
        ))
    layout_kwargs = dict(
        title=title, barmode="group",
        xaxis_title="日期", yaxis_title="金额 (¥)",
        margin=dict(t=40, b=20, l=20, r=20),
    )
    if date_range:
        layout_kwargs["xaxis_range"] = list(date_range)
    fig.update_layout(**layout_kwargs)
    return fig


def monthly_trend(df: pd.DataFrame) -> go.Figure:
    """Monthly income vs expense area chart."""
    if df.empty:
        return _empty_figure("暂无数据")
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=df["month"], y=df["income"], name="收入",
        fill="tozeroy", line=dict(color="#22c55e"),
    ))
    fig.add_trace(go.Scatter(
        x=df["month"], y=df["expense"], name="支出",
        fill="tozeroy", line=dict(color="#ef4444"),
    ))
    fig.update_layout(
        title="月度趋势", xaxis_title="月份", yaxis_title="金额 (¥)",
        margin=dict(t=40, b=20, l=20, r=20),
    )
    return fig


def sunburst_chart(df: pd.DataFrame) -> go.Figure:
    """Sunburst chart for category hierarchy."""
    if df.empty:
        return _empty_figure("暂无数据")
    fig = px.sunburst(
        df, path=["category"], values="total",
        title="支出分类层级",
    )
    fig.update_layout(margin=dict(t=40, b=20, l=20, r=20))
    return fig


def calendar_heatmap(df: pd.DataFrame) -> go.Figure:
    """Calendar heatmap of daily spending."""
    if df.empty:
        return _empty_figure("暂无数据")
    fig = px.density_heatmap(
        df, x=df["date"].dt.dayofweek, y=df["date"].dt.isocalendar().week.astype(int),
        z="expense", title="支出热力图",
        labels={"x": "星期", "y": "周数", "z": "支出"},
        color_continuous_scale="RdYlGn_r",
    )
    fig.update_layout(
        xaxis=dict(ticktext=["一", "二", "三", "四", "五", "六", "日"],
                    tickvals=list(range(7))),
        margin=dict(t=40, b=20, l=20, r=20),
    )
    return fig


def sankey_transfers(df: pd.DataFrame) -> go.Figure:
    """Sankey diagram for transfer flows."""
    if df.empty:
        return _empty_figure("暂无转账数据")

    sources = df["from_source"].unique().tolist()
    targets = df["to_source"].unique().tolist()
    all_labels = list(set(sources + targets))
    label_map = {label: i for i, label in enumerate(all_labels)}

    fig = go.Figure(data=[go.Sankey(
        node=dict(
            pad=15, thickness=20,
            label=all_labels,
        ),
        link=dict(
            source=[label_map.get(s, 0) for s in df["from_source"]],
            target=[label_map.get(t, 0) for t in df["to_source"]],
            value=df["amount"].tolist(),
        ),
    )])
    fig.update_layout(title="资金流向", margin=dict(t=40, b=20, l=20, r=20))
    return fig


def monthly_category_heatmap(pivot: pd.DataFrame) -> go.Figure:
    """Heatmap: rows=categories, columns=months, color=amount."""
    if pivot.empty:
        return _empty_figure("暂无数据")
    fig = go.Figure(data=go.Heatmap(
        z=pivot.values,
        x=pivot.columns.tolist(),
        y=pivot.index.tolist(),
        colorscale="YlOrRd",
        text=pivot.applymap(lambda x: f"¥{x:,.0f}").values,
        texttemplate="%{text}",
        hovertemplate="分类: %{y}<br>月份: %{x}<br>金额: %{text}<extra></extra>",
    ))
    fig.update_layout(
        title="分类月度热力图",
        xaxis_title="", yaxis_title="",
        yaxis=dict(autorange="reversed"),
        margin=dict(t=40, b=20, l=100, r=20),
        height=max(300, len(pivot) * 35 + 80),
    )
    return fig


def tag_bar(df: pd.DataFrame, title: str = "标签消费统计") -> go.Figure:
    """Horizontal bar chart of spending per tag."""
    if df.empty:
        return _empty_figure("暂无标签数据")
    df = df.sort_values("total", ascending=True)
    fig = go.Figure(go.Bar(
        x=df["total"],
        y=df["tag"],
        orientation="h",
        marker_color="#6366f1",
        text=df["total"].apply(lambda x: f"¥{x:,.0f}"),
        textposition="auto",
    ))
    fig.update_layout(
        title=title,
        xaxis_title="金额 (¥)",
        yaxis_title="",
        margin=dict(t=40, b=20, l=80, r=20),
    )
    return fig


def _empty_figure(text: str = "暂无数据") -> go.Figure:
    fig = go.Figure()
    fig.add_annotation(text=text, xref="paper", yref="paper",
                       x=0.5, y=0.5, showarrow=False, font_size=20)
    fig.update_layout(
        xaxis=dict(visible=False), yaxis=dict(visible=False),
        margin=dict(t=20, b=20, l=20, r=20),
    )
    return fig
