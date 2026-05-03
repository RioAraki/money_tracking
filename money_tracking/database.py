"""SQLite database: schema init, CRUD, queries."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

from .config import get_config
from .models import ImportBatch, Transaction

# Categories that are outflows but not consumption (e.g. fund purchases, transfers)
NON_CONSUMPTION_CATEGORIES = ["金融理财", "转账"]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    source_tx_id TEXT NOT NULL,
    source_order_id TEXT,
    tx_time TEXT NOT NULL,
    post_time TEXT,
    amount REAL NOT NULL,
    currency TEXT DEFAULT 'CNY',
    direction TEXT NOT NULL,
    counterparty TEXT,
    description TEXT,
    payment_method TEXT,
    account_id TEXT,
    category TEXT,
    subcategory TEXT,
    source_category TEXT,
    status TEXT DEFAULT 'success',
    refund_amount REAL DEFAULT 0,
    transfer_pair_id TEXT,
    is_internal_transfer INTEGER DEFAULT 0,
    is_orphan INTEGER DEFAULT 0,
    reconciled INTEGER DEFAULT 0,
    raw_data TEXT,
    tags TEXT,
    note TEXT,
    import_batch_id TEXT NOT NULL,
    imported_at TEXT,
    updated_at TEXT,
    UNIQUE(source, source_tx_id)
);

CREATE TABLE IF NOT EXISTS import_batches (
    id TEXT PRIMARY KEY,
    filename TEXT,
    source TEXT,
    file_hash TEXT UNIQUE,
    record_count INTEGER DEFAULT 0,
    new_count INTEGER DEFAULT 0,
    duplicate_count INTEGER DEFAULT 0,
    error_count INTEGER DEFAULT 0,
    imported_at TEXT
);

CREATE TABLE IF NOT EXISTS transfer_pairs (
    id TEXT PRIMARY KEY,
    from_tx_id INTEGER,
    to_tx_id INTEGER,
    amount REAL,
    detected_by TEXT,
    confidence REAL,
    confirmed INTEGER DEFAULT 0,
    created_at TEXT,
    FOREIGN KEY (from_tx_id) REFERENCES transactions(id),
    FOREIGN KEY (to_tx_id) REFERENCES transactions(id)
);

CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    parent_name TEXT,
    icon TEXT,
    budget_monthly REAL
);

CREATE INDEX IF NOT EXISTS idx_tx_source ON transactions(source);
CREATE INDEX IF NOT EXISTS idx_tx_time ON transactions(tx_time);
CREATE INDEX IF NOT EXISTS idx_tx_category ON transactions(category);
CREATE INDEX IF NOT EXISTS idx_tx_direction ON transactions(direction);
CREATE INDEX IF NOT EXISTS idx_tx_transfer ON transactions(is_internal_transfer);
CREATE INDEX IF NOT EXISTS idx_tx_orphan ON transactions(is_orphan);
CREATE INDEX IF NOT EXISTS idx_tx_batch ON transactions(import_batch_id);
"""


def get_db_path(config_path: Optional[str] = None) -> Path:
    cfg = get_config(config_path)
    # Resolve relative to project root (where config.yaml lives)
    db_path = Path(cfg.paths.database)
    if not db_path.is_absolute():
        from .config import _find_config_path
        project_root = _find_config_path().parent
        db_path = project_root / db_path
    return db_path


def get_connection(db_path: Optional[Path] = None, check_same_thread: bool = True) -> sqlite3.Connection:
    if db_path is None:
        db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(conn: sqlite3.Connection):
    conn.executescript(SCHEMA_SQL)
    # Add is_excluded column if missing (schema migration)
    try:
        conn.execute("ALTER TABLE transactions ADD COLUMN is_excluded INTEGER DEFAULT 0")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # column already exists
    conn.commit()


def insert_batch(conn: sqlite3.Connection, batch: ImportBatch) -> str:
    conn.execute(
        """INSERT OR IGNORE INTO import_batches
           (id, filename, source, file_hash, record_count, new_count,
            duplicate_count, error_count, imported_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            batch.id, batch.filename, batch.source, batch.file_hash,
            batch.record_count, batch.new_count, batch.duplicate_count,
            batch.error_count, batch.imported_at.isoformat(),
        ),
    )
    conn.commit()
    return batch.id


def update_batch(conn: sqlite3.Connection, batch: ImportBatch):
    conn.execute(
        """UPDATE import_batches
           SET record_count=?, new_count=?, duplicate_count=?, error_count=?
           WHERE id=?""",
        (batch.record_count, batch.new_count, batch.duplicate_count,
         batch.error_count, batch.id),
    )
    conn.commit()


def insert_transaction(conn: sqlite3.Connection, tx: Transaction) -> Optional[int]:
    """Insert transaction, returns row id or None if duplicate."""
    try:
        cur = conn.execute(
            """INSERT INTO transactions
               (source, source_tx_id, source_order_id, tx_time, post_time,
                amount, currency, direction, counterparty, description,
                payment_method, account_id, category, subcategory, source_category,
                status, refund_amount, transfer_pair_id, is_internal_transfer,
                is_orphan, reconciled, raw_data, tags, note,
                import_batch_id, imported_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                tx.source, tx.source_tx_id, tx.source_order_id,
                tx.tx_time.isoformat(), tx.post_time.isoformat() if tx.post_time else None,
                tx.amount, tx.currency, tx.direction.value,
                tx.counterparty, tx.description,
                tx.payment_method, tx.account_id,
                tx.category, tx.subcategory, tx.source_category,
                tx.status.value, tx.refund_amount,
                tx.transfer_pair_id, int(tx.is_internal_transfer),
                int(tx.is_orphan), int(tx.reconciled),
                tx.raw_data, tx.tags, tx.note,
                tx.import_batch_id, datetime.now().isoformat(), datetime.now().isoformat(),
            ),
        )
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return None


def batch_insert_transactions(conn: sqlite3.Connection, txs: list[Transaction]) -> tuple[int, int]:
    """Insert batch of transactions. Returns (new_count, duplicate_count)."""
    new_count = 0
    dup_count = 0
    for tx in txs:
        result = insert_transaction(conn, tx)
        if result is not None:
            new_count += 1
        else:
            dup_count += 1
    conn.commit()
    return new_count, dup_count


def update_transaction_annotation(conn: sqlite3.Connection, tx_id: int, is_excluded: bool, note: str | None = None):
    """Update the annotation (is_excluded flag and note) for a transaction."""
    conn.execute(
        "UPDATE transactions SET is_excluded=?, note=?, updated_at=? WHERE id=?",
        (int(is_excluded), note, datetime.now().isoformat(), tx_id),
    )
    conn.commit()


def update_transaction_category(conn: sqlite3.Connection, tx_id: int, category: str | None):
    """Update the category for a transaction."""
    conn.execute(
        "UPDATE transactions SET category=?, updated_at=? WHERE id=?",
        (category if category else None, datetime.now().isoformat(), tx_id),
    )
    conn.commit()


def propagate_category(conn: sqlite3.Connection, tx_id: int) -> int:
    """Learn from a manual category assignment: apply the same category to
    other uncategorized transactions with the same counterparty or description pattern.

    Returns the number of additionally updated transactions.
    """
    row = conn.execute(
        "SELECT category, counterparty, description FROM transactions WHERE id=?",
        (tx_id,),
    ).fetchone()
    if not row or not row["category"]:
        return 0

    category = row["category"]
    now = datetime.now().isoformat()
    total = 0

    # Strategy 1: same counterparty (exact match, most reliable)
    counterparty = row["counterparty"]
    if counterparty and counterparty.strip():
        cur = conn.execute(
            """UPDATE transactions
               SET category=?, updated_at=?
               WHERE counterparty=? AND (category IS NULL OR category='')
                 AND id != ?""",
            (category, now, counterparty, tx_id),
        )
        total += cur.rowcount

    # Strategy 2: same description (exact match, for meituan-like sources where counterparty is None)
    description = row["description"]
    if description and description.strip() and not counterparty:
        cur = conn.execute(
            """UPDATE transactions
               SET category=?, updated_at=?
               WHERE description=? AND (category IS NULL OR category='')
                 AND counterparty IS NULL AND id != ?""",
            (category, now, description, tx_id),
        )
        total += cur.rowcount

    if total > 0:
        conn.commit()
    return total


def update_transaction_tags(conn: sqlite3.Connection, tx_id: int, tags: str | None):
    """Update tags for a transaction."""
    conn.execute(
        "UPDATE transactions SET tags=?, updated_at=? WHERE id=?",
        (tags, datetime.now().isoformat(), tx_id),
    )
    conn.commit()


def get_tag_breakdown(
    conn: sqlite3.Connection,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    exclude_excluded: bool = False,
    exclude_non_consumption: bool = False,
) -> list[dict]:
    """Get spending aggregated by individual tag (tags are comma-separated)."""
    conditions = [
        "is_internal_transfer = 0",
        "status = 'success'",
        "direction = 'expense'",
        "tags IS NOT NULL AND tags != ''",
    ]
    params: list = []
    if start_date:
        conditions.append("tx_time >= ?")
        params.append(start_date)
    if end_date:
        conditions.append("tx_time <= ?")
        params.append(end_date)
    if exclude_excluded:
        conditions.append("COALESCE(is_excluded, 0) = 0")
    if exclude_non_consumption:
        nc_placeholders = ",".join("?" for _ in NON_CONSUMPTION_CATEGORIES)
        conditions.append(f"COALESCE(category, '') NOT IN ({nc_placeholders})")
        params.extend(NON_CONSUMPTION_CATEGORIES)

    where = " AND ".join(conditions)
    rows = conn.execute(
        f"SELECT tags, amount FROM transactions WHERE {where}",
        params,
    ).fetchall()

    from collections import defaultdict
    tag_totals: dict[str, dict] = defaultdict(lambda: {"total": 0.0, "count": 0})
    for row in rows:
        amount = row["amount"]
        for tag in row["tags"].split(","):
            tag = tag.strip()
            if tag:
                tag_totals[tag]["total"] += amount
                tag_totals[tag]["count"] += 1

    return sorted(
        [{"tag": k, "total": v["total"], "count": v["count"]} for k, v in tag_totals.items()],
        key=lambda x: x["total"],
        reverse=True,
    )


def tx_exists(conn: sqlite3.Connection, source: str, source_tx_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM transactions WHERE source=? AND source_tx_id=?",
        (source, source_tx_id),
    ).fetchone()
    return row is not None


def query_transactions(
    conn: sqlite3.Connection,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    source: Optional[str] = None,
    category: Optional[str] = None,
    direction: Optional[str] = None,
    include_transfers: bool = False,
    only_orphans: bool = False,
    search: Optional[str] = None,
    limit: int = 1000,
    offset: int = 0,
) -> list[dict]:
    """Flexible query with filters."""
    conditions = []
    params = []

    if start_date:
        conditions.append("tx_time >= ?")
        params.append(start_date)
    if end_date:
        conditions.append("tx_time <= ?")
        params.append(end_date)
    if source:
        conditions.append("source = ?")
        params.append(source)
    if category:
        conditions.append("category = ?")
        params.append(category)
    if direction:
        conditions.append("direction = ?")
        params.append(direction)
    if not include_transfers:
        conditions.append("is_internal_transfer = 0")
    if only_orphans:
        conditions.append("is_orphan = 1")
    if search:
        conditions.append("(description LIKE ? OR counterparty LIKE ? OR note LIKE ?)")
        pattern = f"%{search}%"
        params.extend([pattern, pattern, pattern])

    where = " AND ".join(conditions) if conditions else "1=1"
    sql = f"""SELECT * FROM transactions
              WHERE {where}
              ORDER BY tx_time DESC
              LIMIT ? OFFSET ?"""
    params.extend([limit, offset])

    rows = conn.execute(sql, params).fetchall()
    return [dict(row) for row in rows]


def get_summary_stats(
    conn: sqlite3.Connection,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> dict:
    """Get income/expense/net summary with net-outflow and consumption totals."""
    conditions = ["is_internal_transfer = 0", "status = 'success'"]
    params = []
    if start_date:
        conditions.append("tx_time >= ?")
        params.append(start_date)
    if end_date:
        conditions.append("tx_time <= ?")
        params.append(end_date)

    where = " AND ".join(conditions)

    # Build the non-consumption exclusion clause
    nc_placeholders = ",".join("?" for _ in NON_CONSUMPTION_CATEGORIES)

    row = conn.execute(
        f"""SELECT
            COALESCE(SUM(CASE WHEN direction='income' THEN amount ELSE 0 END), 0) as total_income,
            COALESCE(SUM(CASE WHEN direction='expense' THEN amount ELSE 0 END), 0) as total_expense,
            COALESCE(SUM(CASE WHEN direction='expense' AND COALESCE(is_excluded, 0)=0
                         THEN amount ELSE 0 END), 0) as total_net_outflow,
            COALESCE(SUM(CASE WHEN direction='expense' AND COALESCE(is_excluded, 0)=0
                         AND COALESCE(category, '') NOT IN ({nc_placeholders})
                         THEN amount ELSE 0 END), 0) as total_consumption,
            COUNT(*) as tx_count
            FROM transactions WHERE {where}""",
        NON_CONSUMPTION_CATEGORIES + params,
    ).fetchone()

    income = row["total_income"]
    expense = row["total_expense"]
    return {
        "total_income": income,
        "total_expense": expense,
        "total_net_outflow": row["total_net_outflow"],
        "total_consumption": row["total_consumption"],
        "net": income - expense,
        "savings_rate": (income - expense) / income if income > 0 else 0,
        "tx_count": row["tx_count"],
    }


def get_category_breakdown(
    conn: sqlite3.Connection,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    direction: str = "expense",
    exclude_excluded: bool = False,
    exclude_non_consumption: bool = False,
) -> list[dict]:
    conditions = [
        "is_internal_transfer = 0",
        "status = 'success'",
        "direction = ?",
    ]
    params: list = [direction]
    if start_date:
        conditions.append("tx_time >= ?")
        params.append(start_date)
    if end_date:
        conditions.append("tx_time <= ?")
        params.append(end_date)
    if exclude_excluded:
        conditions.append("COALESCE(is_excluded, 0) = 0")
    if exclude_non_consumption:
        nc_placeholders = ",".join("?" for _ in NON_CONSUMPTION_CATEGORIES)
        conditions.append(f"COALESCE(category, '') NOT IN ({nc_placeholders})")
        params.extend(NON_CONSUMPTION_CATEGORIES)

    where = " AND ".join(conditions)
    rows = conn.execute(
        f"""SELECT COALESCE(category, '未分类') as category,
            SUM(amount) as total, COUNT(*) as count
            FROM transactions WHERE {where}
            GROUP BY category ORDER BY total DESC""",
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def get_daily_totals(
    conn: sqlite3.Connection,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> list[dict]:
    conditions = ["is_internal_transfer = 0", "status = 'success'"]
    params = []
    if start_date:
        conditions.append("tx_time >= ?")
        params.append(start_date)
    if end_date:
        conditions.append("tx_time <= ?")
        params.append(end_date)

    where = " AND ".join(conditions)
    nc_placeholders = ",".join("?" for _ in NON_CONSUMPTION_CATEGORIES)
    rows = conn.execute(
        f"""SELECT DATE(tx_time) as date,
            SUM(CASE WHEN direction='expense' THEN amount ELSE 0 END) as expense,
            SUM(CASE WHEN direction='income' THEN amount ELSE 0 END) as income,
            SUM(CASE WHEN direction='expense' AND COALESCE(is_excluded, 0)=0
                THEN amount ELSE 0 END) as net_outflow,
            SUM(CASE WHEN direction='expense' AND COALESCE(is_excluded, 0)=0
                AND COALESCE(category, '') NOT IN ({nc_placeholders})
                THEN amount ELSE 0 END) as consumption,
            COUNT(*) as count
            FROM transactions WHERE {where}
            GROUP BY DATE(tx_time) ORDER BY date""",
        NON_CONSUMPTION_CATEGORIES + params,
    ).fetchall()
    return [dict(r) for r in rows]


def get_monthly_totals(conn: sqlite3.Connection) -> list[dict]:
    nc_placeholders = ",".join("?" for _ in NON_CONSUMPTION_CATEGORIES)
    rows = conn.execute(
        f"""SELECT strftime('%Y-%m', tx_time) as month,
           SUM(CASE WHEN direction='expense' THEN amount ELSE 0 END) as expense,
           SUM(CASE WHEN direction='income' THEN amount ELSE 0 END) as income,
           SUM(CASE WHEN direction='expense' AND COALESCE(is_excluded, 0)=0
               THEN amount ELSE 0 END) as net_outflow,
           SUM(CASE WHEN direction='expense' AND COALESCE(is_excluded, 0)=0
               AND COALESCE(category, '') NOT IN ({nc_placeholders})
               THEN amount ELSE 0 END) as consumption,
           COUNT(*) as count
           FROM transactions
           WHERE is_internal_transfer = 0 AND status = 'success'
           GROUP BY month ORDER BY month""",
        NON_CONSUMPTION_CATEGORIES,
    ).fetchall()
    return [dict(r) for r in rows]


def get_monthly_category_breakdown(
    conn: sqlite3.Connection,
    n_months: int = 6,
    exclude_non_consumption: bool = False,
) -> list[dict]:
    """Get spending per (month, category) for the last n_months."""
    from datetime import date, timedelta

    # Compute start date: first day of the month n_months ago
    today = date.today()
    # Go back n_months
    month = today.month - n_months
    year = today.year
    while month <= 0:
        month += 12
        year -= 1
    start_date = f"{year:04d}-{month:02d}-01"

    conditions = [
        "is_internal_transfer = 0",
        "status = 'success'",
        "direction = 'expense'",
        "COALESCE(is_excluded, 0) = 0",
        "tx_time >= ?",
    ]
    params: list = [start_date]

    if exclude_non_consumption:
        nc_placeholders = ",".join("?" for _ in NON_CONSUMPTION_CATEGORIES)
        conditions.append(f"COALESCE(category, '') NOT IN ({nc_placeholders})")
        params.extend(NON_CONSUMPTION_CATEGORIES)

    where = " AND ".join(conditions)
    rows = conn.execute(
        f"""SELECT strftime('%Y-%m', tx_time) as month,
                   COALESCE(category, '未分类') as category,
                   SUM(amount) as total,
                   COUNT(*) as count
            FROM transactions
            WHERE {where}
            GROUP BY month, category
            ORDER BY month, total DESC""",
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def get_transfer_pairs(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT tp.*,
           t1.source as from_source, t1.description as from_desc, t1.amount as from_amount,
           t2.source as to_source, t2.description as to_desc, t2.amount as to_amount
           FROM transfer_pairs tp
           LEFT JOIN transactions t1 ON tp.from_tx_id = t1.id
           LEFT JOIN transactions t2 ON tp.to_tx_id = t2.id
           ORDER BY tp.created_at DESC"""
    ).fetchall()
    return [dict(r) for r in rows]


def insert_transfer_pair(conn: sqlite3.Connection, pair_id: str,
                         from_tx_id: int, to_tx_id: int, amount: float,
                         detected_by: str, confidence: float):
    conn.execute(
        """INSERT OR IGNORE INTO transfer_pairs
           (id, from_tx_id, to_tx_id, amount, detected_by, confidence, confirmed, created_at)
           VALUES (?, ?, ?, ?, ?, ?, 0, ?)""",
        (pair_id, from_tx_id, to_tx_id, amount, detected_by, confidence,
         datetime.now().isoformat()),
    )
    conn.execute(
        "UPDATE transactions SET transfer_pair_id=?, is_internal_transfer=1 WHERE id IN (?,?)",
        (pair_id, from_tx_id, to_tx_id),
    )
    conn.commit()
