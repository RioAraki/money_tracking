"""Tests for Alipay parser."""

from pathlib import Path

from money_tracking.parsers.alipay import AlipayParser


def test_alipay_can_parse(sample_dir):
    parser = AlipayParser(sample_dir / "alipay_sample.csv")
    assert parser.can_parse()


def test_alipay_parse(sample_dir):
    parser = AlipayParser(sample_dir / "alipay_sample.csv")
    txs = parser.parse()
    # Should have some transactions (closed ones are skipped)
    assert len(txs) > 0
    # Check first transaction
    tx = txs[0]
    assert tx.source == "alipay"
    assert tx.amount > 0
    assert tx.source_tx_id


def test_alipay_directions(sample_dir):
    parser = AlipayParser(sample_dir / "alipay_sample.csv")
    txs = parser.parse()
    directions = {tx.direction.value for tx in txs}
    assert "expense" in directions
    assert "income" in directions


def test_alipay_skips_closed(sample_dir):
    parser = AlipayParser(sample_dir / "alipay_sample.csv")
    txs = parser.parse()
    statuses = {tx.status.value for tx in txs}
    assert "closed" not in statuses
