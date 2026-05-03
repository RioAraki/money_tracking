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

# Bank statement transaction types that are the bank-side view of terminal payments
# (Alipay/WeChat payments that already appear in terminal exports)
BANK_SHADOW_KEYWORDS = [
    "一网通支付",
    "快捷支付",
    "银联快捷支付",
    "银联渠道转入",
    "银联线上有卡支付",
    "银联无卡自助消费",
    "网联收款",
]


def detect_transfers(conn: sqlite3.Connection, config: AppConfig):
    """Run transfer detection on all unprocessed transactions."""
    td = config.transfer_detection

    # Step 1: Config keyword-based detection
    if td.keywords:
        _keyword_detection(conn, td.keywords)

    # Step 2: Bank-specific internal transfer detection
    _bank_internal_detection(conn)

    # Step 3: Bank shadow detection (bank-side of terminal payments)
    _bank_shadow_detection(conn)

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


def _bank_internal_detection(conn: sqlite3.Connection):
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

    conn.execute(
        f"""UPDATE transactions
            SET is_internal_transfer = 1
            WHERE is_internal_transfer = 0
            AND source IN ({src_ph})
            AND ({where})""",
        [*bank_sources, *params],
    )
    conn.commit()


def _bank_shadow_detection(conn: sqlite3.Connection):
    """Flag bank statement 'shadow' transactions (bank-side view of terminal payments).

    These are transactions like '一网通支付' which are the bank debiting the account
    for an Alipay/WeChat payment — the actual expense is already recorded in the
    terminal export, so the bank record is a duplicate.
    """
    conditions = []
    params = []
    for kw in BANK_SHADOW_KEYWORDS:
        conditions.append("description LIKE ?")
        params.append(f"%{kw}%")

    if not conditions:
        return

    where = " OR ".join(conditions)
    bank_sources = ("abc", "icbc", "cmb_debit")
    src_ph = ",".join("?" for _ in bank_sources)

    conn.execute(
        f"""UPDATE transactions
            SET is_internal_transfer = 1
            WHERE is_internal_transfer = 0
            AND source IN ({src_ph})
            AND ({where})""",
        [*bank_sources, *params],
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
