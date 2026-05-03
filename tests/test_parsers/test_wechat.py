"""Tests for WeChat parser."""

from money_tracking.parsers.wechat import WeChatParser


def test_wechat_can_parse(sample_dir):
    parser = WeChatParser(sample_dir / "wechat_sample.csv")
    assert parser.can_parse()


def test_wechat_parse(sample_dir):
    parser = WeChatParser(sample_dir / "wechat_sample.csv")
    txs = parser.parse()
    assert len(txs) > 0
    tx = txs[0]
    assert tx.source == "wechat"
    assert tx.amount > 0


def test_wechat_payment_method_extraction(sample_dir):
    parser = WeChatParser(sample_dir / "wechat_sample.csv")
    txs = parser.parse()
    methods = [tx.payment_method for tx in txs if tx.payment_method]
    assert len(methods) > 0
