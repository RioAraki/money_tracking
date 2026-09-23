"""Transfer detection: keyword matching + bank shadow detection + amount/time pair matching."""

from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import datetime, timedelta

from ..config import AppConfig
from ..database import insert_transfer_pair


# Bank statement transaction types that are always internal transfers
# (credit card repayments, fund purchases, etc.)
BANK_INTERNAL_KEYWORDS = [
    "掌上生活还款",
    "信用卡还款",
    "信用卡自动还款",
    "结售汇",
    "冲补账",
    "账户结息",
]

# Sources whose exports are "terminal" records (rich merchant detail). A bank
# statement line is a duplicate "shadow" only if the same payment also appears
# in one of these — otherwise it is a genuine standalone bank payment.
TERMINAL_SOURCES = ("alipay", "wechat", "meituan")
BANK_SOURCES = ("abc", "icbc", "cmb_debit")

# Time tolerance for matching a bank line to its terminal counterpart. Bank PDFs
# often carry only a date (00:00), so those match anywhere within the same day.
SHADOW_MATCH_WINDOW_HOURS = 2
SHADOW_AMOUNT_TOLERANCE = 0.01


def detect_transfers(conn: sqlite3.Connection, config: AppConfig):
    """Run transfer detection on all unprocessed transactions."""
    td = config.transfer_detection

    # Categories that are real financial-management activity (fund/investment
    # purchases, insurance, etc.), NOT internal transfers. A "一网通支付" fund
    # buy from a debit card is a genuine 金融理财 expense, so the bank-side
    # heuristics below must not sweep it up as an internal-transfer shadow.
    # These are default-excluded from spending via is_excluded instead.
    skip_categories = config.default_exclude_categories

    # Step 1: Config keyword-based detection
    if td.keywords:
        _keyword_detection(conn, td.keywords)

    # Step 2: Bank-specific internal transfer detection
    _bank_internal_detection(conn, skip_categories)

    # Step 3: Bank shadow detection (bank-side of terminal payments)
    _bank_shadow_detection(conn, skip_categories)

    # Step 4: Amount+time pair matching for remaining
    _pair_matching(conn, td.match_window_hours, td.amount_tolerance)


def _keyword_detection(conn: sqlite3.Connection, keywords: list[str]):
    """Mark transactions as internal transfer if description/counterparty matches keywords."""
    if not keywords:
        return

    conditions = []
    params = []
    for kw in keywords:
        conditions.append("(description LIKE ? OR counterparty LIKE ?)")
        params.extend([f"%{kw}%", f"%{kw}%"])

    where = " OR ".join(conditions)
    conn.execute(
        f"""UPDATE transactions
            SET is_internal_transfer = 1
            WHERE is_internal_transfer = 0
            AND transfer_pair_id IS NULL
            AND ({where})""",
        params,
    )
    conn.commit()


def _bank_internal_detection(conn: sqlite3.Connection, skip_categories: list[str] | None = None):
    """Flag bank statement transactions that are always internal (credit card repayments, etc.)."""
    conditions = []
    params = []
    for kw in BANK_INTERNAL_KEYWORDS:
        conditions.append("description LIKE ?")
        params.append(f"%{kw}%")

    if not conditions:
        return

    where = " OR ".join(conditions)
    bank_sources = ("abc", "icbc", "cmb_debit")
    src_ph = ",".join("?" for _ in bank_sources)

    cat_clause = ""
    cat_params: list = []
    if skip_categories:
        cat_ph = ",".join("?" for _ in skip_categories)
        cat_clause = f" AND (category IS NULL OR category NOT IN ({cat_ph}))"
        cat_params = list(skip_categories)

    conn.execute(
        f"""UPDATE transactions
            SET is_internal_transfer = 1
            WHERE is_internal_transfer = 0
            AND source IN ({src_ph})
            AND ({where}){cat_clause}""",
        [*bank_sources, *params, *cat_params],
    )
    conn.commit()


def _shadow_window(tx_time: str) -> tuple[str, str]:
    """Return the [lo, hi] ISO time window a bank line may match a terminal record in.

    Bank PDF lines usually carry only a date (00:00) → match anywhere that day.
    Lines with a real timestamp match within ±SHADOW_MATCH_WINDOW_HOURS.
    """
    if len(tx_time) <= 10 or tx_time[11:] in ("00:00:00", "00:00", ""):
        return tx_time[:10] + "T00:00:00", tx_time[:10] + "T23:59:59"
    dt = datetime.fromisoformat(tx_time)
    lo = (dt - timedelta(hours=SHADOW_MATCH_WINDOW_HOURS)).isoformat()
    hi = (dt + timedelta(hours=SHADOW_MATCH_WINDOW_HOURS)).isoformat()
    return lo, hi


def _bank_shadow_detection(conn: sqlite3.Connection, skip_categories: list[str] | None = None):
    """Flag bank statement lines that are duplicate 'shadows' of a terminal payment.

    A bank line is a shadow ONLY when the *same* payment (same amount, close in
    time, same expense direction) also appears in a terminal export (Alipay /
    WeChat / Meituan). We keep the richer terminal record and mark the bank line
    is_internal_transfer=1 so the expense is counted once, not twice.

    This is match-based, not keyword-based: '一网通支付' etc. is 招行's generic
    label for *all* online debit payments (fund buys, P2P transfers, direct
    merchant payments) and only a minority are true terminal duplicates. Matching
    against the actual terminal record avoids hiding real standalone spending.

    Rows in a default-exclude category (金融理财 fund purchases) are skipped: they
    are handled via is_excluded and stay classified as 金融理财 rather than being
    reclassified as internal transfers.
    """
    skip = set(skip_categories or [])

    bank_ph = ",".join("?" for _ in BANK_SOURCES)
    bank_rows = conn.execute(
        f"""SELECT id, tx_time, amount, category FROM transactions
            WHERE source IN ({bank_ph})
            AND direction = 'expense'
            AND is_internal_transfer = 0
            AND transfer_pair_id IS NULL
            ORDER BY tx_time""",
        [*BANK_SOURCES],
    ).fetchall()

    term_ph = ",".join("?" for _ in TERMINAL_SOURCES)
    term_rows = conn.execute(
        f"""SELECT id, tx_time, amount FROM transactions
            WHERE source IN ({term_ph})
            AND direction = 'expense'
            AND is_internal_transfer = 0
            AND transfer_pair_id IS NULL
            ORDER BY tx_time""",
        [*TERMINAL_SOURCES],
    ).fetchall()

    used: set = set()
    shadow_ids: list[int] = []
    for b in bank_rows:
        if b["category"] in skip:
            continue
        lo, hi = _shadow_window(b["tx_time"])
        for tr in term_rows:
            if tr["id"] in used:
                continue
            if abs(tr["amount"] - b["amount"]) < SHADOW_AMOUNT_TOLERANCE and lo <= tr["tx_time"] <= hi:
                used.add(tr["id"])
                shadow_ids.append(b["id"])
                break

    if shadow_ids:
        conn.executemany(
            "UPDATE transactions SET is_internal_transfer = 1 WHERE id = ?",
            [(i,) for i in shadow_ids],
        )
        conn.commit()


def _pair_matching(conn: sqlite3.Connection, window_hours: int, tolerance: float):
    """Find expense→income pairs across sources within time window and matching amount."""
    expenses = conn.execute(
        """SELECT id, source, tx_time, amount FROM transactions
           WHERE direction = 'expense'
           AND transfer_pair_id IS NULL
           AND is_internal_transfer = 1
           ORDER BY tx_time"""
    ).fetchall()

    for exp in expenses:
        exp_time = datetime.fromisoformat(exp["tx_time"])
        window_start = (exp_time - timedelta(hours=window_hours)).isoformat()
        window_end = (exp_time + timedelta(hours=window_hours)).isoformat()

        match = conn.execute(
            """SELECT id FROM transactions
               WHERE direction = 'income'
               AND source != ?
               AND transfer_pair_id IS NULL
               AND ABS(amount - ?) < ?
               AND tx_time BETWEEN ? AND ?
               LIMIT 1""",
            (exp["source"], exp["amount"], tolerance, window_start, window_end),
        ).fetchone()

        if match:
            pair_id = str(uuid.uuid4())
            insert_transfer_pair(
                conn, pair_id,
                from_tx_id=exp["id"],
                to_tx_id=match["id"],
                amount=exp["amount"],
                detected_by="amount_time_pair",
                confidence=0.8,
            )
