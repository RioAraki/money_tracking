"""Deduplication: skip transactions already in the database."""

from __future__ import annotations

import sqlite3

from ..database import tx_exists
from ..models import Transaction


def deduplicate(conn: sqlite3.Connection, transactions: list[Transaction]) -> list[Transaction]:
    """Filter out transactions that already exist in the database."""
    unique = []
    seen = set()

    for tx in transactions:
        key = (tx.source, tx.source_tx_id)
        if key in seen:
            continue
        seen.add(key)

        if not tx_exists(conn, tx.source, tx.source_tx_id):
            unique.append(tx)

    skipped = len(transactions) - len(unique)
    if skipped > 0:
        print(f"  Dedup: skipped {skipped} existing transactions")

    return unique
