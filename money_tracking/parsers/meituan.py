"""Meituan (美团) order/payment export parser."""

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


class MeituanParser(BaseParser):
    source_name = "meituan"

    # Real Meituan export columns (11 columns)
    COL_MAP = {
        "交易创建时间": "tx_time",
        "交易成功时间": "success_time",
        "交易类型": "tx_type",
        "订单标题": "description",
        "收/支": "direction",
        "支付方式": "payment_method",
        "订单金额": "order_amount",
        "实付金额": "amount",
        "交易单号": "tx_id",
        "商家单号": "order_id",
        "备注": "note",
        # Fallbacks for older formats
        "订单号": "tx_id",
        "订单时间": "tx_time",
        "商品": "description",
        "商品名称": "description",
        "商家": "counterparty",
        "商家名称": "counterparty",
        "支付金额": "amount",
        "订单状态": "status",
        "状态": "status",
    }

    HEADER_MARKERS = ["交易创建时间", "订单标题", "交易单号", "实付金额", "订单号"]

    def can_parse(self) -> bool:
        if self.file_path.suffix.lower() != ".csv":
            return False
        head = read_file_head(self.file_path)
        return "美团" in head and ("交易" in head or "订单" in head)

    def parse(self) -> list[Transaction]:
        # Meituan uses UTF-8 with BOM, 19 header lines before column header
        attempts = [
            ("utf-8-sig", 19),
            ("utf-8-sig", 20),
            ("utf-8", 19),
            ("utf-8", 20),
            ("utf-8-sig", 0),
            ("utf-8", 0),
        ]

        df = None
        for enc, skip_top in attempts:
            self.errors.clear()
            df = self._read_csv(encoding=enc, skip_rows_top=skip_top, skip_rows_bottom=0)
            if df is not None and not df.empty and len(df.columns) >= 5:
                col_text = " ".join(str(c) for c in df.columns)
                if any(m in col_text for m in self.HEADER_MARKERS):
                    break
                # Check first row
                if len(df) > 0:
                    first_row_text = " ".join(str(v).strip() for v in df.iloc[0].values)
                    if any(m in first_row_text for m in self.HEADER_MARKERS):
                        df.columns = [str(v).strip() for v in df.iloc[0].values]
                        df = df.iloc[1:].reset_index(drop=True)
                        break
            df = None

        if df is None or df.empty:
            self.errors.append("No data in Meituan file")
            return []

        # Strip column names
        df.columns = [str(c).strip() for c in df.columns]

        # Rename
        rename = {}
        for orig, mapped in self.COL_MAP.items():
            matches = [c for c in df.columns if orig in c]
            if matches and mapped not in rename.values():
                rename[matches[0]] = mapped
        df = df.rename(columns=rename)

        # Strip string columns
        for col in df.select_dtypes(include=["object"]).columns:
            df[col] = df[col].astype(str).str.strip().str.strip('\t')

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

        # Amount — has ¥ prefix in real data
        amount = parse_amount(row.get("amount", 0))
        if amount == 0:
            return None

        tx_time = parse_datetime(clean_string(row.get("tx_time", "")))
        if tx_time is None:
            tx_time = datetime.now()

        # Direction
        direction_str = clean_string(row.get("direction", ""))
        if "支出" in direction_str:
            direction = Direction.EXPENSE
        elif "收入" in direction_str:
            direction = Direction.INCOME
        else:
            direction = Direction.EXPENSE  # Meituan is mostly expenses

        # Status
        status_str = clean_string(row.get("status", ""))
        if "取消" in status_str or "关闭" in status_str:
            return None

        # Payment method
        payment_method = clean_string(row.get("payment_method", ""))
        if payment_method == "/" or payment_method == "nan":
            payment_method = ""

        note = clean_string(row.get("note", ""))
        if note == "/" or note == "nan":
            note = ""

        # Description — in real data this is the order title
        description = clean_string(row.get("description", ""))

        return Transaction(
            source=self.source_name,
            source_tx_id=tx_id,
            source_order_id=clean_string(row.get("order_id", "")) or None,
            tx_time=tx_time,
            amount=amount,
            direction=direction,
            description=description or None,
            payment_method=payment_method or None,
            status=TxStatus.SUCCESS,
            raw_data=self._row_to_raw_json(row),
            note=note or None,
        )
