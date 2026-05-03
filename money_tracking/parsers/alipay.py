"""Alipay (支付宝) CSV parser."""

from __future__ import annotations

from datetime import datetime

import pandas as pd

from ..models import Direction, Transaction, TxStatus
from .base import BaseParser
from .utils import (
    clean_string,
    detect_encoding,
    parse_amount,
    parse_datetime,
    read_file_head,
)


class AlipayParser(BaseParser):
    source_name = "alipay"

    # Real Alipay web export column mappings (16 columns + trailing empty)
    COL_MAP = {
        "交易号": "tx_id",
        "商家订单号": "order_id",
        "交易创建时间": "tx_time",
        "付款时间": "pay_time",
        "最近修改时间": "modify_time",
        "交易来源地": "tx_source",
        "类型": "tx_type",
        "交易对方": "counterparty",
        "商品名称": "description",
        "金额（元）": "amount",
        "金额": "amount",
        "收/支": "direction",
        "交易状态": "status",
        "服务费（元）": "service_fee",
        "成功退款（元）": "refund_amount",
        "备注": "note",
        "资金状态": "fund_status",
        # Variants (new "交易明细" export format)
        "交易订单号": "tx_id",
        "收/付款方式": "payment_method",
        "交易分类": "category",
        "商品说明": "description2",
        "交易时间": "tx_time",
        "对方": "counterparty",
        "说明": "description",
    }

    # Markers that indicate a real header row (not data)
    HEADER_MARKERS = ["交易号", "交易时间", "交易创建时间", "收/支", "金额"]

    def can_parse(self) -> bool:
        if self.file_path.suffix.lower() != ".csv":
            return False
        head = read_file_head(self.file_path)
        return any(sig in head for sig in ["支付宝", "交易号", "商家订单号"])

    def _find_header_line(self, encoding: str) -> int | None:
        """Scan file to find the CSV header row index."""
        try:
            with open(self.file_path, "r", encoding=encoding, errors="replace") as f:
                for i, line in enumerate(f):
                    if i > 50:
                        break
                    if sum(1 for m in self.HEADER_MARKERS if m in line) >= 2:
                        return i
        except Exception:
            pass
        return None

    def parse(self) -> list[Transaction]:
        encoding = detect_encoding(self.file_path)

        # Smart header detection: scan for the header row dynamically
        header_line = self._find_header_line(encoding)
        if header_line is None and encoding != "gbk":
            header_line = self._find_header_line("gbk")

        # Build attempts: detected header first, then known fixed values
        attempts = []
        if header_line is not None:
            attempts.extend([
                (encoding, header_line, 0),
                ("gbk", header_line, 0),
                (encoding, header_line, 7),
                ("gbk", header_line, 7),
            ])

        # Fallback to known skip values
        attempts.extend([
            (encoding, 5, 7),
            ("gbk", 5, 7),
            (encoding, 4, 7),
            ("gbk", 4, 7),
            ("utf-8", 5, 7),
            ("utf-8", 4, 7),
            (encoding, 3, 7),
            ("utf-8", 3, 7),
            ("gbk", 3, 7),
            (encoding, 0, 0),
            ("utf-8", 0, 0),
            ("gbk", 0, 0),
        ])

        df = None
        for enc, skip_top, skip_bot in attempts:
            self.errors.clear()
            df = self._read_csv(encoding=enc, skip_rows_top=skip_top, skip_rows_bottom=skip_bot)
            if df is not None and not df.empty and len(df.columns) > 3:
                col_text = " ".join(str(c) for c in df.columns)
                if any(m in col_text for m in self.HEADER_MARKERS):
                    break
                # Check first row for header-in-data
                if len(df) > 0:
                    first_row_vals = [str(v).strip() for v in df.iloc[0].values]
                    first_row_text = " ".join(first_row_vals)
                    if any(m in first_row_text for m in self.HEADER_MARKERS):
                        df.columns = first_row_vals
                        df = df.iloc[1:].reset_index(drop=True)
                        break
            df = None

        if df is None or df.empty:
            self.errors.append("No data found in Alipay file")
            return []

        # Strip whitespace and tabs from column names (Alipay pads with spaces/tabs)
        df.columns = [str(c).strip().strip('\t') for c in df.columns]
        # Strip whitespace/tabs from all string values
        for col in df.select_dtypes(include=["object"]).columns:
            df[col] = df[col].astype(str).str.strip().str.strip('\t')

        # Drop empty trailing column (from trailing comma)
        df = df.loc[:, df.columns != ""]
        empty_cols = [c for c in df.columns if c.strip() == "" or c == "nan"]
        if empty_cols:
            df = df.drop(columns=empty_cols)

        # Rename columns
        rename = {}
        for orig, mapped in self.COL_MAP.items():
            matches = [c for c in df.columns if orig in c]
            if matches and mapped not in rename.values():
                rename[matches[0]] = mapped
        df = df.rename(columns=rename)

        transactions = []
        for idx, row in df.iterrows():
            try:
                tx = self._parse_row(row)
                if tx:
                    transactions.append(tx)
            except Exception as e:
                self.errors.append(f"Row {idx}: {e}")

        return transactions

    def _parse_row(self, row: pd.Series) -> Transaction | None:
        tx_id = clean_string(row.get("tx_id", ""))
        if not tx_id or tx_id == "nan":
            return None

        # Parse direction from 收/支 column
        direction_str = clean_string(row.get("direction", ""))
        fund_status = clean_string(row.get("fund_status", ""))

        if "支出" in direction_str:
            direction = Direction.EXPENSE
        elif "收入" in direction_str:
            direction = Direction.INCOME
        elif "不计收支" in direction_str:
            # Use fund_status as fallback
            if "已支出" in fund_status:
                direction = Direction.EXPENSE
            elif "已收入" in fund_status:
                direction = Direction.INCOME
            else:
                direction = Direction.NEUTRAL
        else:
            direction = Direction.NEUTRAL

        # Parse amount
        amount = parse_amount(row.get("amount", 0))
        if amount == 0:
            return None

        # Parse time
        tx_time = parse_datetime(clean_string(row.get("tx_time", "")))
        if tx_time is None:
            tx_time = datetime.now()

        # Parse status — real Alipay has: 交易成功, 付款成功, 等待确认收货, 交易关闭, etc.
        status_str = clean_string(row.get("status", ""))
        if "成功" in status_str or "确认收货" in status_str:
            status = TxStatus.SUCCESS
        elif "退款" in status_str:
            status = TxStatus.REFUND
        elif "关闭" in status_str:
            status = TxStatus.CLOSED
        elif "等待" in status_str:
            # "等待确认收货" means money already paid — treat as success
            if "收货" in status_str:
                status = TxStatus.SUCCESS
            else:
                status = TxStatus.PENDING
        else:
            status = TxStatus.SUCCESS

        # Skip closed transactions
        if status == TxStatus.CLOSED:
            return None

        # Refund handling
        refund_amount = parse_amount(row.get("refund_amount", 0))

        description = clean_string(row.get("description", ""))
        desc2 = clean_string(row.get("description2", ""))
        if desc2 and desc2 != "nan":
            description = f"{description} {desc2}".strip()

        return Transaction(
            source=self.source_name,
            source_tx_id=tx_id,
            source_order_id=clean_string(row.get("order_id", "")) or None,
            tx_time=tx_time,
            amount=amount,
            direction=direction,
            counterparty=clean_string(row.get("counterparty", "")) or None,
            description=description or None,
            payment_method=clean_string(row.get("payment_method", "")) or None,
            source_category=clean_string(row.get("category", "")) or None,
            status=status,
            refund_amount=refund_amount,
            raw_data=self._row_to_raw_json(row),
            note=clean_string(row.get("note", "")) or None,
        )
