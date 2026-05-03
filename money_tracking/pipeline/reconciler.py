"""Reconciliation: cross-check bank statements against terminal transactions."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta


def reconcile(conn: sqlite3.Connection, tolerance_days: int = 1, amount_tolerance: float = 0.01):
    """Find orphan transactions in bank statements that have no matching terminal transaction.

    Bank statement expenses without a matching Alipay/WeChat/CMB credit expense
    within tolerance_days → marked as orphan.
    """
    bank_sources = ("abc", "icbc", "cmb_debit")
    terminal_sources = ("alipay", "wechat", "cmb_credit", "meituan")

    # Get unreconciled bank expenses
    placeholders = ",".join("?" for _ in bank_sources)
    bank_txs = conn.execute(
        f"""SELECT id, tx_time, amount, description FROM transactions
            WHERE source IN ({placeholders})
            AND direction = 'expense'
            AND is_internal_transfer = 0
            AND reconciled = 0
            ORDER BY tx_time""",
        bank_sources,
    ).fetchall()

    terminal_ph = ",".join("?" for _ in terminal_sources)
    orphan_count = 0
    matched_count = 0

    for btx in bank_txs:
        btx_time = datetime.fromisoformat(btx["tx_time"])
        window_start = (btx_time - timedelta(days=tolerance_days)).isoformat()
        window_end = (btx_time + timedelta(days=tolerance_days)).isoformat()

        match = conn.execute(
            f"""SELECT id FROM transactions
                WHERE source IN ({terminal_ph})
                AND direction = 'expense'
                AND ABS(amount - ?) < ?
                AND tx_time BETWEEN ? AND ?
                LIMIT 1""",
            (*terminal_sources, btx["amount"], amount_tolerance, window_start, window_end),
        ).fetchone()

        if match:
            conn.execute(
                "UPDATE transactions SET reconciled = 1 WHERE id IN (?, ?)",
                (btx["id"], match["id"]),
            )
            matched_count += 1
        else:
            conn.execute(
                "UPDATE transactions SET is_orphan = 1, reconciled = 1 WHERE id = ?",
                (btx["id"],),
            )
            orphan_count += 1

    conn.commit()
    if orphan_count or matched_count:
        print(f"  Reconciliation: {matched_count} matched, {orphan_count} orphans found")
