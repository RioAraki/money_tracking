"""Tests for dedup pipeline."""

from datetime import datetime

from money_tracking.database import batch_insert_transactions
from money_tracking.models import Direction, Transaction
from money_tracking.pipeline.dedup import deduplicate


def _make_tx(tx_id: str, amount: float = 10.0) -> Transaction:
    return Transaction(
        source="test",
        source_tx_id=tx_id,
        tx_time=datetime(2024, 1, 1),
        amount=amount,
        direction=Direction.EXPENSE,
        import_batch_id="test-batch",
    )


def test_dedup_removes_existing(tmp_db):
    conn, _ = tmp_db
    # Insert one transaction
    batch_insert_transactions(conn, [_make_tx("tx001")])

    # Try to deduplicate a batch that includes the existing one
    new_txs = [_make_tx("tx001"), _make_tx("tx002"), _make_tx("tx003")]
    result = deduplicate(conn, new_txs)

    assert len(result) == 2
    ids = {tx.source_tx_id for tx in result}
    assert "tx001" not in ids
    assert "tx002" in ids
    assert "tx003" in ids


def test_dedup_handles_empty(tmp_db):
    conn, _ = tmp_db
    result = deduplicate(conn, [])
    assert result == []


def test_dedup_removes_in_batch_duplicates(tmp_db):
    conn, _ = tmp_db
    txs = [_make_tx("tx001"), _make_tx("tx001"), _make_tx("tx002")]
    result = deduplicate(conn, txs)
    assert len(result) == 2
