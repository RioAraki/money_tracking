"""Cached database queries for the dashboard."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pandas as pd
import streamlit as st

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from money_tracking.config import get_config, _find_config_path
from money_tracking.database import (
    get_category_breakdown,
    get_connection,
    get_daily_totals,
    get_db_path,
    get_monthly_category_breakdown,
    get_monthly_totals,
    get_summary_stats,
    get_tag_breakdown,
    get_transfer_pairs,
    init_db,
    propagate_category,
    query_transactions,
    update_transaction_annotation,
    update_transaction_category,
)


@st.cache_resource
def get_db_connection():
    db_path = get_db_path()
    conn = get_connection(db_path, check_same_thread=False)
    init_db(conn)
    return conn


def get_conn():
    return get_db_connection()


@st.cache_data(ttl=60)
def load_transactions(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    source: Optional[str] = None,
    category: Optional[str] = None,
    direction: Optional[str] = None,
    include_transfers: bool = False,
    only_orphans: bool = False,
    search: Optional[str] = None,
    limit: int = 5000,
) -> pd.DataFrame:
    conn = get_conn()
    rows = query_transactions(
        conn, start_date, end_date, source, category, direction,
        include_transfers, only_orphans, search, limit,
    )
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    if "tx_time" in df.columns:
        df["tx_time"] = pd.to_datetime(df["tx_time"])
        df["date"] = df["tx_time"].dt.date
    return df


@st.cache_data(ttl=60)
def load_summary(start_date: Optional[str] = None, end_date: Optional[str] = None) -> dict:
    conn = get_conn()
    return get_summary_stats(conn, start_date, end_date)


@st.cache_data(ttl=60)
def load_category_breakdown(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    direction: str = "expense",
    exclude_excluded: bool = False,
    exclude_non_consumption: bool = False,
) -> pd.DataFrame:
    conn = get_conn()
    rows = get_category_breakdown(
        conn, start_date, end_date, direction,
        exclude_excluded=exclude_excluded,
        exclude_non_consumption=exclude_non_consumption,
    )
    return pd.DataFrame(rows) if rows else pd.DataFrame()


@st.cache_data(ttl=60)
def load_daily_totals(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> pd.DataFrame:
    conn = get_conn()
    rows = get_daily_totals(conn, start_date, end_date)
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["date"])
    return df


@st.cache_data(ttl=60)
def load_monthly_totals() -> pd.DataFrame:
    conn = get_conn()
    rows = get_monthly_totals(conn)
    return pd.DataFrame(rows) if rows else pd.DataFrame()


@st.cache_data(ttl=60)
def load_transfer_pairs() -> pd.DataFrame:
    conn = get_conn()
    rows = get_transfer_pairs(conn)
    return pd.DataFrame(rows) if rows else pd.DataFrame()


@st.cache_data(ttl=60)
def get_expense_days() -> dict[str, float]:
    """Return dict mapping 'YYYY-MM-DD' -> total expense for that day."""
    conn = get_conn()
    rows = conn.execute(
        """SELECT DATE(tx_time) as day, SUM(amount) as total
           FROM transactions
           WHERE direction='expense' AND is_internal_transfer=0 AND status='success'
           GROUP BY DATE(tx_time)"""
    ).fetchall()
    return {r["day"]: r["total"] for r in rows}


@st.cache_data(ttl=60)
def get_expense_month_totals() -> dict[str, float]:
    """Return dict mapping 'YYYY-MM' -> total expense for that month."""
    conn = get_conn()
    rows = conn.execute(
        """SELECT strftime('%Y-%m', tx_time) as month, SUM(amount) as total
           FROM transactions
           WHERE direction='expense' AND is_internal_transfer=0 AND status='success'
           GROUP BY strftime('%Y-%m', tx_time)"""
    ).fetchall()
    return {r["month"]: r["total"] for r in rows}


@st.cache_data(ttl=60)
def get_available_months() -> list[str]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT DISTINCT strftime('%Y-%m', tx_time) as month FROM transactions ORDER BY month DESC"
    ).fetchall()
    return [r["month"] for r in rows]


@st.cache_data(ttl=60)
def get_available_sources() -> list[str]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT DISTINCT source FROM transactions ORDER BY source"
    ).fetchall()
    return [r["source"] for r in rows]


@st.cache_data(ttl=60)
def load_tag_breakdown(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    exclude_excluded: bool = False,
    exclude_non_consumption: bool = False,
) -> pd.DataFrame:
    conn = get_conn()
    rows = get_tag_breakdown(
        conn, start_date, end_date,
        exclude_excluded=exclude_excluded,
        exclude_non_consumption=exclude_non_consumption,
    )
    return pd.DataFrame(rows) if rows else pd.DataFrame()


@st.cache_data(ttl=60)
def load_monthly_category_breakdown(
    n_months: int = 6,
    exclude_non_consumption: bool = False,
) -> pd.DataFrame:
    conn = get_conn()
    rows = get_monthly_category_breakdown(
        conn, n_months,
        exclude_non_consumption=exclude_non_consumption,
    )
    return pd.DataFrame(rows) if rows else pd.DataFrame()


@st.cache_data(ttl=60)
def get_available_categories() -> list[str]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT DISTINCT category FROM transactions WHERE category IS NOT NULL ORDER BY category"
    ).fetchall()
    return [r["category"] for r in rows]


def save_annotations(changes: list[dict]) -> int:
    """Save annotation changes (is_excluded, note, category) and clear caches.

    Each dict in changes should have keys: id, is_excluded, note.
    Optionally includes 'category' for category changes.

    Returns the number of additionally propagated category changes.
    """
    conn = get_conn()
    propagated = 0
    for change in changes:
        update_transaction_annotation(
            conn,
            tx_id=change["id"],
            is_excluded=change["is_excluded"],
            note=change.get("note"),
        )
        if "category" in change:
            update_transaction_category(
                conn,
                tx_id=change["id"],
                category=change["category"],
            )
            propagated += propagate_category(conn, change["id"])
    _clear_all_caches()
    return propagated


def infer_categories(tx_rows: pd.DataFrame, categories: list[str]) -> dict[int, str]:
    """Infer categories using OpenAI LLM.

    Reads OPENAI_API_KEY from environment. Returns dict mapping tx id -> category.
    """
    import json
    import os

    if tx_rows.empty or not categories:
        return {}

    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        return {}

    try:
        from openai import OpenAI
    except ImportError:
        return {}

    client = OpenAI(api_key=api_key)

    items = []
    id_map = {}
    for local_idx, (_, row) in enumerate(tx_rows.iterrows()):
        parts = []
        if row.get("description"):
            parts.append(f"描述: {row['description']}")
        if row.get("counterparty"):
            parts.append(f"对方: {row['counterparty']}")
        if row.get("source_category"):
            parts.append(f"来源分类: {row['source_category']}")
        if row.get("source"):
            parts.append(f"来源: {row['source']}")
        parts.append(f"金额: {row.get('amount', 0)}")
        if row.get("direction"):
            parts.append(f"方向: {row['direction']}")
        items.append(f"[{local_idx}] {' | '.join(parts)}")
        id_map[local_idx] = int(row["id"])

    categories_str = ", ".join(categories)
    tx_list = "\n".join(items)

    prompt = f"""你是一个个人财务分类助手。请根据交易信息推测每笔交易最可能的分类。

可选分类: {categories_str}

交易列表:
{tx_list}

请返回一个 JSON 对象，key 是交易编号（方括号中的数字），value 是你推测的分类。
只返回 JSON，不要其他内容。如果某笔交易实在无法判断，分类设为 "其他"。

示例格式:
{{"0": "餐饮美食", "1": "交通出行", "2": "其他"}}"""

    try:
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=2048,
        )
        text = response.choices[0].message.content.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        result = json.loads(text)
        valid = set(categories)
        return {
            id_map[int(k)]: v
            for k, v in result.items()
            if int(k) in id_map and v in valid
        }
    except Exception:
        return {}


def save_inferred_categories(inferred: dict[int, str]):
    """Save LLM-inferred categories to DB and clear caches."""
    conn = get_conn()
    for tx_id, category in inferred.items():
        update_transaction_category(conn, tx_id, category)
    _clear_all_caches()


def _clear_all_caches():
    """Clear all cached data so metrics/charts refresh."""
    load_transactions.clear()
    load_summary.clear()
    load_category_breakdown.clear()
    load_tag_breakdown.clear()
    load_monthly_category_breakdown.clear()
    load_daily_totals.clear()
    load_monthly_totals.clear()
    get_expense_days.clear()
    get_expense_month_totals.clear()
