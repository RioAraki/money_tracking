"""Streamlit dashboard — single-page app with calendar sidebar."""

import sys
from pathlib import Path

# Ensure project root is in path
_project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_project_root))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Load .env from project root
_env_file = _project_root / ".env"
if _env_file.exists():
    import os
    for line in _env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(
    page_title="记账助手",
    page_icon="💰",
    layout="wide",
    initial_sidebar_state="expanded",
)

from components.calendar_view import render_calendar_sidebar
from components.charts import (
    category_donut,
    daily_bar,
    monthly_category_heatmap,
    monthly_trend,
    sankey_transfers,
    sunburst_chart,
    tag_bar,
)
from components.data_loader import (
    get_available_categories,
    get_available_months,
    get_expense_days,
    get_expense_month_totals,
    infer_categories,
    load_category_breakdown,
    load_daily_totals,
    load_monthly_category_breakdown,
    load_monthly_totals,
    load_summary,
    load_tag_breakdown,
    load_transactions,
    load_transfer_pairs,
    save_annotations,
    save_inferred_categories,
)
from components.url_state import bind, bind_choice, parse_bool, set_param

# ── Check for data ──────────────────────────────────────────────────────────

months = get_available_months()

if not months:
    st.title("💰 记账助手")
    st.info("暂无数据。请先导入账单文件：")
    st.code("python -m money_tracking import data/raw/your_file.csv", language="bash")
    st.markdown("支持的格式：支付宝CSV、微信支付CSV、招商银行信用卡PDF/CSV、银行流水CSV、美团CSV")
    st.stop()

# ── Calendar sidebar ────────────────────────────────────────────────────────

expense_days = get_expense_days()
selection = render_calendar_sidebar(expense_days, months)

start = selection["start_date"]
end = selection["end_date"]
label = selection["label"]
mode = selection["selection_mode"]

# ── Sidebar toggle ─────────────────────────────────────────────────────────
st.sidebar.markdown("---")
_on_nc_change = bind("include_financial", "nc", False, parse_bool)
include_financial = st.sidebar.toggle(
    "包含非消费支出",
    key="include_financial",
    on_change=_on_nc_change,
    help="开启后图表/指标将包含金融理财、转账等非消费类别",
)
exclude_nc = not include_financial

# ── Main area: header + metrics ─────────────────────────────────────────────

st.title(f"📅 {label} 支出明细")

# Load expense transactions for selected period
txs = load_transactions(
    start_date=start,
    end_date=end,
    direction="expense",
    include_transfers=False,
    limit=5000,
)

tx_count = len(txs)

# Metrics live in placeholders so they can be refreshed in place after saving,
# without a st.rerun() (which would wipe the table's column sorting).
num_metrics = 4 if mode == "month" else 3
metric_slots = [col.empty() for col in st.columns(num_metrics)]


def render_metrics():
    summary = load_summary(start, end)
    metric_slots[0].metric("一切支出", f"¥{summary['total_net_outflow']:,.2f}")
    display_consumption = (
        summary["total_net_outflow"] if include_financial else summary["total_consumption"]
    )
    metric_slots[1].metric("消费支出", f"¥{display_consumption:,.2f}")
    metric_slots[2].metric("交易笔数", f"{tx_count} 笔")
    if mode == "month":
        from datetime import datetime as dt
        days_in_range = (
            dt.fromisoformat(end.replace("T23:59:59", "")) - dt.fromisoformat(start)
        ).days + 1
        daily_avg = summary["total_consumption"] / days_in_range if days_in_range > 0 else 0
        metric_slots[3].metric("日均消费", f"¥{daily_avg:,.2f}")


render_metrics()

st.markdown("---")

# ── Transaction table with annotation editing ──────────────────────────────

if not txs.empty:
    def _build_display_df(source_txs):
        """Columns shown in the editor, newest first."""
        display_cols = ["id", "tx_time", "source", "amount", "counterparty",
                        "description", "category", "is_excluded", "note"]
        available_cols = [c for c in display_cols if c in source_txs.columns]
        df = source_txs[available_cols].copy()
        df["is_excluded"] = df["is_excluded"].fillna(0).astype(bool)
        df["note"] = df["note"].fillna("")
        df["category"] = df["category"].fillna("")
        return df.sort_values("tx_time", ascending=False).reset_index(drop=True)

    # The table's column sorting (clicking a header) is client-side state that
    # Streamlit throws away whenever the data it receives changes. So the editor
    # is fed a DataFrame that is kept stable across reruns and only rebuilt when
    # the selected period changes or a reload is explicitly requested — saving
    # no longer reshuffles the table back to "newest first".
    editor_period = (start, end)
    reload_requested = st.session_state.pop("editor_reload", False)
    if st.session_state.get("editor_period") != editor_period or reload_requested:
        st.session_state["editor_df"] = _build_display_df(txs)
        # Separate baseline of what is currently stored in the DB. It is updated
        # after every save while editor_df stays byte-identical, so un-doing a
        # just-saved edit is still detected as a change.
        st.session_state["editor_saved"] = st.session_state["editor_df"].copy()
        st.session_state["editor_period"] = editor_period
    display_df = st.session_state["editor_df"]
    saved_df = st.session_state["editor_saved"]

    # Build category options: config categories + any existing DB categories
    from money_tracking.config import get_config
    cfg = get_config()
    config_categories = [r.category for r in cfg.categorization_rules if r.category]
    db_categories = get_available_categories()
    all_categories = sorted(set(config_categories + db_categories + [""]))

    col_config = {
        "id": None,  # hide id column
        "tx_time": st.column_config.DatetimeColumn("时间", format="YYYY-MM-DD HH:mm"),
        "source": st.column_config.TextColumn("来源"),
        "amount": st.column_config.NumberColumn("金额", format="¥%.2f"),
        "counterparty": st.column_config.TextColumn("对方"),
        "description": st.column_config.TextColumn("描述"),
        "category": st.column_config.SelectboxColumn(
            "分类",
            options=all_categories,
            help="选择或修改交易分类",
        ),
        "is_excluded": st.column_config.CheckboxColumn("排除", help="勾选后从支出统计中排除"),
        "note": st.column_config.TextColumn("备注", help="添加备注说明"),
    }

    edited_df = st.data_editor(
        display_df,
        column_config=col_config,
        disabled=["tx_time", "source", "amount", "counterparty", "description"],
        hide_index=True,
        use_container_width=True,
        key="tx_editor",
    )

    # Count uncategorized rows on current page
    uncategorized_mask = edited_df["category"].isin(["", None]) | edited_df["category"].isna()
    uncategorized_count = int(uncategorized_mask.sum())

    # Action buttons — tight layout
    btn_col1, btn_col2, btn_col3, _ = st.columns([1, 1.2, 1.1, 7])

    with btn_col1:
        save_clicked = st.button("💾 保存修改", type="primary")
    with btn_col2:
        infer_clicked = st.button(
            f"🤖 推测分类（{uncategorized_count}）",
            disabled=(uncategorized_count == 0),
            help="基于规则为未分类交易自动推测分类",
        )
    with btn_col3:
        reload_clicked = st.button(
            "🔄 重新加载",
            help="从数据库重新读取表格（会重置表头排序）",
        )

    if reload_clicked:
        st.session_state["editor_reload"] = True
        st.rerun()

    if save_clicked:
        changes = []
        for idx in range(len(edited_df)):
            orig_excluded = saved_df.iloc[idx]["is_excluded"]
            orig_note = saved_df.iloc[idx]["note"]
            orig_category = saved_df.iloc[idx]["category"]
            new_excluded = edited_df.iloc[idx]["is_excluded"]
            new_note = edited_df.iloc[idx]["note"]
            new_category = edited_df.iloc[idx]["category"]
            if new_excluded != orig_excluded or new_note != orig_note or new_category != orig_category:
                change = {
                    "id": int(edited_df.iloc[idx]["id"]),
                    "is_excluded": bool(new_excluded),
                    "note": new_note if new_note else None,
                }
                if new_category != orig_category:
                    change["category"] = new_category if new_category else None
                changes.append(change)
        if changes:
            propagated = save_annotations(changes)
            st.session_state["editor_saved"] = edited_df.copy()
            # Refresh the numbers in place. No st.rerun() on purpose: it would
            # remount the table and drop whatever column sorting is active.
            render_metrics()
            msg = f"已保存 {len(changes)} 条修改"
            if propagated > 0:
                msg += f"，同时自动归类了 {propagated} 条相似交易（「🔄 重新加载」后可见）"
            st.success(msg)
        else:
            st.info("没有变更需要保存")

    if infer_clicked:
        with st.spinner("LLM 正在推测分类..."):
            uncategorized_ids = edited_df.loc[uncategorized_mask, "id"].tolist()
            full_txs = txs[txs["id"].isin(uncategorized_ids)]

            inferred = infer_categories(full_txs, config_categories)

            if inferred:
                save_inferred_categories(inferred)
                st.success(f"已推测 {len(inferred)} 条分类")
                st.session_state["editor_reload"] = True
                st.rerun()
            else:
                st.warning("未能推测分类，请确认已设置 OPENAI_API_KEY 环境变量")
else:
    st.info("所选时段暂无支出记录")

# ── Tabs for charts and analysis ────────────────────────────────────────────

tab_charts, tab_category, tab_trends, tab_compare, tab_search, tab_transfers = st.tabs(
    ["图表", "分类", "趋势", "月度对比", "搜索", "转账/孤立"]
)

# ── Tab: 图表 ───────────────────────────────────────────────────────────────

with tab_charts:
    col_left, col_right = st.columns([1, 2])

    with col_left:
        cat_df = load_category_breakdown(
            start, end, "expense",
            exclude_excluded=True, exclude_non_consumption=exclude_nc,
        )
        fig = category_donut(cat_df, title="消费分类")

        from streamlit_plotly_events import plotly_events
        clicked = plotly_events(fig, click_event=True, override_height=400, key="cat_pie")

        # Extract selected category from pie click
        import plotly.colors as pc
        pie_colors = pc.qualitative.Plotly

        # Selection lives in the URL so it survives reruns and refreshes
        selected_category = st.query_params.get("cat") or None

        # React only to a *new* click: plotly_events keeps returning the last
        # event on unrelated reruns (e.g. after saving the table).
        if clicked and "pointNumber" in clicked[0]:
            click_sig = f"{clicked[0].get('curveNumber')}:{clicked[0]['pointNumber']}"
            if st.session_state.get("_cat_click_sig") != click_sig:
                st.session_state["_cat_click_sig"] = click_sig
                idx = clicked[0]["pointNumber"]
                if not cat_df.empty and idx < len(cat_df):
                    selected_category = cat_df.iloc[idx]["category"]
                    set_param("cat", selected_category)

        # A category from an old URL may not exist in the current period
        if selected_category is not None and (
            cat_df.empty or selected_category not in set(cat_df["category"])
        ):
            selected_category = None
            set_param("cat", None)

        selected_color = None
        if selected_category is not None:
            idx = list(cat_df["category"]).index(selected_category)
            selected_color = pie_colors[idx % len(pie_colors)]
            st.caption(f"已选：**{selected_category}**")

            def _clear_category():
                # on_click runs before the rerun, so the URL loses ?cat= too
                set_param("cat", None)
                st.session_state.pop("_cat_click_sig", None)

            st.button("清除选择", key="clear_cat", on_click=_clear_category)

    # Compute date range for full month/period display
    bar_date_range = (pd.Timestamp(start) - pd.Timedelta(days=1), pd.Timestamp(end) + pd.Timedelta(days=1))

    with col_right:
        if selected_category:
            # Show daily breakdown for the selected category
            cat_txs = load_transactions(
                start_date=start, end_date=end,
                direction="expense", category=selected_category,
                include_transfers=False, limit=5000,
            )
            if not cat_txs.empty and "date" in cat_txs.columns:
                daily_cat = cat_txs.groupby("date")["amount"].sum().reset_index()
                daily_cat.columns = ["date", "expense"]
                daily_cat["date"] = pd.to_datetime(daily_cat["date"])
            else:
                daily_cat = pd.DataFrame()
            fig = daily_bar(
                daily_cat, title=f"每日消费 — {selected_category}",
                date_range=bar_date_range, bar_color=selected_color,
            )
        else:
            daily_df = load_daily_totals(start, end)
            # Use consumption or net_outflow based on toggle
            if not daily_df.empty:
                chart_df = daily_df.copy()
                expense_col = "consumption" if exclude_nc else "net_outflow"
                if expense_col in chart_df.columns:
                    chart_df["expense"] = chart_df[expense_col]
            else:
                chart_df = daily_df
            fig = daily_bar(chart_df, title="每日消费支出", date_range=bar_date_range)
        st.plotly_chart(fig, use_container_width=True)

    # Top spending categories table
    if not cat_df.empty:
        st.markdown("### 消费分类排名")
        cat_display = cat_df.copy()
        cat_display.columns = ["类别", "金额", "笔数"]
        cat_display["金额"] = cat_display["金额"].apply(lambda x: f"¥{x:,.2f}")
        st.dataframe(cat_display, use_container_width=True, hide_index=True)

    # Tag breakdown bar chart
    tag_df = load_tag_breakdown(
        start, end,
        exclude_excluded=True,
        exclude_non_consumption=exclude_nc,
    )
    if not tag_df.empty:
        st.markdown("### 标签消费统计")
        fig = tag_bar(tag_df, title="按标签统计消费")
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.markdown("### 标签消费统计")
        st.info("暂无标签数据。标签在导入时自动生成，或运行 `python -m money_tracking retag` 为已有数据补充标签。")

# ── Tab: 分类 ───────────────────────────────────────────────────────────────

with tab_category:
    cat_df = load_category_breakdown(
        start, end, "expense",
        exclude_excluded=True, exclude_non_consumption=exclude_nc,
    )
    if not cat_df.empty:
        col1, col2 = st.columns([1, 1])

        with col1:
            fig = sunburst_chart(cat_df)
            st.plotly_chart(fig, use_container_width=True)

        with col2:
            st.markdown("### 消费分类金额")
            for _, row in cat_df.iterrows():
                pct = row["total"] / cat_df["total"].sum() * 100
                st.markdown(f"**{row['category']}**: ¥{row['total']:,.2f} ({pct:.1f}%)")
                st.progress(min(pct / 100, 1.0))

        # Category trend over months (consumption only)
        st.markdown("---")
        st.markdown("### 分类月度趋势")

        from money_tracking.database import NON_CONSUMPTION_CATEGORIES

        cat_txs = load_transactions(
            start_date=start, end_date=end,
            direction="expense",
            include_transfers=False,
            limit=10000,
        )

        if not cat_txs.empty and "category" in cat_txs.columns and "tx_time" in cat_txs.columns:
            # Filter to consumption only
            cat_txs = cat_txs[cat_txs["is_excluded"].fillna(0) == 0]
            cat_txs = cat_txs[~cat_txs["category"].fillna("").isin(NON_CONSUMPTION_CATEGORIES)]

            cat_txs["month"] = cat_txs["tx_time"].dt.to_period("M").astype(str)
            monthly_cat = cat_txs.groupby(["month", "category"])["amount"].sum().reset_index()
            if not monthly_cat.empty:
                fig = px.bar(
                    monthly_cat, x="month", y="amount", color="category",
                    title="各分类月度消费",
                    labels={"month": "月份", "amount": "金额", "category": "分类"},
                )
                st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("暂无消费数据")

# ── Tab: 趋势 ───────────────────────────────────────────────────────────────

with tab_trends:
    # Monthly trend: show both 一切支出 and 消费支出
    monthly_df = load_monthly_totals()
    if not monthly_df.empty:
        fig = go.Figure()
        fig.add_trace(go.Scatter(
            x=monthly_df["month"], y=monthly_df["net_outflow"], name="一切支出",
            fill="tozeroy", line=dict(color="#ef4444"),
        ))
        fig.add_trace(go.Scatter(
            x=monthly_df["month"], y=monthly_df["consumption"], name="消费支出",
            fill="tozeroy", line=dict(color="#f59e0b"),
        ))
        fig.update_layout(
            title="月度支出趋势", xaxis_title="月份", yaxis_title="金额 (¥)",
            margin=dict(t=40, b=20, l=20, r=20),
        )
        st.plotly_chart(fig, use_container_width=True)

    # Daily rolling average (consumption)
    st.markdown("---")
    daily_df = load_daily_totals(start, end)
    if not daily_df.empty:
        st.markdown("### 日均消费趋势（7日/30日滚动平均）")
        daily_df = daily_df.sort_values("date")
        daily_df["rolling_7d"] = daily_df["consumption"].rolling(7, min_periods=1).mean()
        daily_df["rolling_30d"] = daily_df["consumption"].rolling(30, min_periods=1).mean()

        fig3 = go.Figure()
        fig3.add_trace(go.Scatter(
            x=daily_df["date"], y=daily_df["consumption"],
            name="每日消费", mode="markers", marker=dict(size=3, color="#94a3b8"),
        ))
        fig3.add_trace(go.Scatter(
            x=daily_df["date"], y=daily_df["rolling_7d"],
            name="7日均值", line=dict(color="#3b82f6", width=2),
        ))
        fig3.add_trace(go.Scatter(
            x=daily_df["date"], y=daily_df["rolling_30d"],
            name="30日均值", line=dict(color="#f59e0b", width=2),
        ))
        fig3.update_layout(
            title="消费滚动平均", xaxis_title="日期", yaxis_title="金额 (¥)",
            margin=dict(t=40, b=20, l=20, r=20),
        )
        st.plotly_chart(fig3, use_container_width=True)
    else:
        st.info("暂无趋势数据")

# ── Tab: 月度对比 ──────────────────────────────────────────────────────────

with tab_compare:
    _on_n_months = bind_choice("n_months", "mc", list(range(3, 13)), 6, int)
    n_months = st.select_slider(
        "显示月数", options=list(range(3, 13)),
        key="n_months", on_change=_on_n_months,
    )

    raw_mc = load_monthly_category_breakdown(
        n_months=n_months, exclude_non_consumption=exclude_nc,
    )

    if not raw_mc.empty:
        # Build pivot: categories as rows, months as columns
        pivot = raw_mc.pivot_table(
            index="category", columns="month", values="total",
            fill_value=0, aggfunc="sum",
        )
        months_sorted = sorted(pivot.columns)
        pivot = pivot[months_sorted]

        # Sort categories by total descending
        pivot = pivot.loc[pivot.sum(axis=1).sort_values(ascending=False).index]

        # Compute MoM percentage changes
        mom_pct = pd.DataFrame(index=pivot.index, columns=months_sorted)
        for i, m in enumerate(months_sorted):
            if i == 0:
                mom_pct[m] = float("nan")
            else:
                prev = months_sorted[i - 1]
                prev_vals = pivot[prev].replace(0, float("nan"))
                mom_pct[m] = ((pivot[m] - pivot[prev]) / prev_vals * 100)

        # Build display table with amounts and MoM indicators
        display = pd.DataFrame(index=pivot.index, columns=months_sorted)
        for m in months_sorted:
            for cat in pivot.index:
                amt = pivot.loc[cat, m]
                pct = mom_pct.loc[cat, m]
                cell = f"¥{amt:,.0f}"
                if pd.notna(pct):
                    sign = "+" if pct > 0 else ""
                    cell += f" ({sign}{pct:.0f}%)"
                elif amt > 0 and (months_sorted.index(m) > 0):
                    cell += " (新)"
                display.loc[cat, m] = cell

        # Add average column
        display["平均"] = pivot.mean(axis=1).apply(lambda x: f"¥{x:,.0f}")

        # Add total row
        totals = pivot.sum()
        total_row = [f"¥{totals[m]:,.0f}" for m in months_sorted] + [f"¥{totals.mean():,.0f}"]
        display.loc["合计"] = total_row

        # Color styling based on MoM change
        def _style_cell(val, cat, month):
            if cat == "合计" or month not in mom_pct.columns or cat not in mom_pct.index:
                return ""
            pct = mom_pct.loc[cat, month]
            if pd.isna(pct):
                return ""
            if pct > 20:
                return "background-color: rgba(239, 68, 68, 0.3)"
            elif pct > 0:
                return "background-color: rgba(239, 68, 68, 0.12)"
            elif pct < -20:
                return "background-color: rgba(34, 197, 94, 0.3)"
            elif pct < 0:
                return "background-color: rgba(34, 197, 94, 0.12)"
            return ""

        def _apply_styles(styler):
            for month in months_sorted:
                styler = styler.applymap(
                    lambda val, m=month: _style_cell(val, val, m),
                    subset=pd.IndexSlice[:, [month]],
                )
            return styler

        # Use a simpler approach: build a color matrix
        color_df = pd.DataFrame("", index=display.index, columns=display.columns)
        for cat in pivot.index:
            for m in months_sorted:
                color_df.loc[cat, m] = _style_cell("", cat, m)

        styled = display.style.apply(
            lambda col: color_df[col.name] if col.name in color_df.columns else [""] * len(col),
            axis=0,
        )

        st.markdown("### 分类月度对比")
        st.dataframe(styled, use_container_width=True, height=min(700, (len(display) + 1) * 38 + 40))

        # Heatmap
        st.markdown("### 热力图")
        fig = monthly_category_heatmap(pivot)
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("暂无月度对比数据")

# ── Tab: 搜索 ───────────────────────────────────────────────────────────────

with tab_search:
    _on_search = bind("search_term", "q", "")
    search_term = st.text_input(
        "搜索（描述、对方、备注）",
        key="search_term", on_change=_on_search,
        placeholder="输入关键词...",
    )

    search_txs = load_transactions(
        start_date=start,
        end_date=end,
        direction="expense",
        include_transfers=False,
        search=search_term if search_term else None,
        limit=5000,
    )

    if not search_txs.empty:
        st.markdown(f"找到 **{len(search_txs)}** 条记录")

        display_cols = ["tx_time", "source", "amount", "counterparty",
                        "description", "category", "payment_method"]
        available = [c for c in display_cols if c in search_txs.columns]
        st.dataframe(
            search_txs[available].sort_values("tx_time", ascending=False),
            use_container_width=True, hide_index=True,
        )

        # CSV export
        st.markdown("---")
        csv_data = search_txs[available].to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            label="📥 导出 CSV",
            data=csv_data,
            file_name="expense_export.csv",
            mime="text/csv",
        )

        # Summary
        col1, col2 = st.columns(2)
        col1.metric("支出合计", f"¥{search_txs['amount'].sum():,.2f}")
        col2.metric("记录数", len(search_txs))
    else:
        st.info("未找到匹配的支出记录")

# ── Tab: 转账/孤立 ──────────────────────────────────────────────────────────

with tab_transfers:
    sub_tab_transfer, sub_tab_orphan = st.tabs(["🔄 转账配对", "🔍 孤立交易"])

    with sub_tab_transfer:
        pairs_df = load_transfer_pairs()
        if not pairs_df.empty:
            st.markdown(f"### 检测到 {len(pairs_df)} 组转账配对")
            fig = sankey_transfers(pairs_df)
            st.plotly_chart(fig, use_container_width=True)

            st.markdown("### 转账配对明细")
            display_cols = [c for c in ["from_source", "from_desc", "from_amount",
                                         "to_source", "to_desc", "to_amount",
                                         "confidence", "confirmed"]
                            if c in pairs_df.columns]
            if display_cols:
                st.dataframe(pairs_df[display_cols], use_container_width=True, hide_index=True)
        else:
            st.info("暂无转账配对数据")

        st.markdown("---")
        st.markdown("### 所有标记为内部转账的交易")
        transfers = load_transactions(include_transfers=True)
        if not transfers.empty:
            internal = transfers[transfers.get("is_internal_transfer", False) == 1]
            if not internal.empty:
                dcols = ["tx_time", "source", "direction", "amount", "counterparty", "description"]
                avail = [c for c in dcols if c in internal.columns]
                st.dataframe(internal[avail], use_container_width=True, hide_index=True)
            else:
                st.info("暂无内部转账记录")
        else:
            st.info("暂无数据")

    with sub_tab_orphan:
        st.markdown("以下银行流水交易未在终端账单中找到匹配项，"
                    "可能是直接银行支付（房租、水电、POS消费等）。")

        orphans = load_transactions(only_orphans=True, limit=500)
        if not orphans.empty:
            col1, col2 = st.columns(2)
            col1.metric("孤立交易数", len(orphans))
            col2.metric("孤立交易总额", f"¥{orphans['amount'].sum():,.2f}")

            st.markdown("---")
            display_cols = ["tx_time", "source", "direction", "amount",
                            "counterparty", "description", "category"]
            available = [c for c in display_cols if c in orphans.columns]
            st.dataframe(
                orphans[available].sort_values("tx_time", ascending=False),
                use_container_width=True, hide_index=True,
            )
        else:
            st.success("没有孤立交易 — 所有银行流水都已匹配！")
            st.markdown("如果您导入了银行流水，可以运行对账命令来检测孤立交易：")
            st.code("python -m money_tracking reconcile", language="bash")
