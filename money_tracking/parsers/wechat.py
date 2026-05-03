"""WeChat Pay (微信支付) CSV and Excel parser."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd

from ..models import Direction, Transaction, TxStatus
from .base import BaseParser
from .utils import (
    clean_string,
    detect_encoding,
    extract_card_last4,
    parse_amount,
    parse_datetime,
    read_file_head,
)


class WeChatParser(BaseParser):
    source_name = "wechat"

    COL_MAP = {
        "交易时间": "tx_time",
        "交易类型": "tx_type",
        "交易对方": "counterparty",
        "商品": "description",
        "收/支": "direction",
        "金额(元)": "amount",
        "金额": "amount",
        "支付方式": "payment_method",
        "当前状态": "status",
        "交易单号": "tx_id",
        "商户单号": "order_id",
        "备注": "note",
    }

    HEADER_MARKERS = ["交易时间", "交易类型", "收/支", "金额"]

    def can_parse(self) -> bool:
        suffix = self.file_path.suffix.lower()
        if suffix == ".xlsx":
            return self._can_parse_excel()
        if suffix != ".csv":
            return False
        head = read_file_head(self.file_path)
        return "微信支付" in head or "微信支付账单" in head

    def _can_parse_excel(self) -> bool:
        try:
            df = pd.read_excel(self.file_path, header=None, nrows=5, engine="openpyxl")
            text = " ".join(str(v) for v in df.iloc[:, 0].values if v is not None)
            return "微信支付" in text or "微信" in text
        except Exception:
            return False

    def parse(self) -> list[Transaction]:
        if self.file_path.suffix.lower() == ".xlsx":
            return self._parse_excel()
        return self._parse_csv()

    def _parse_excel(self) -> list[Transaction]:
        """Parse WeChat Excel (.xlsx) format."""
        # Try finding the header row by scanning for column markers
        try:
            raw = pd.read_excel(self.file_path, header=None, engine="openpyxl")
        except Exception as e:
            self.errors.append(f"Failed to read Excel: {e}")
            return []

        header_row = None
        for i in range(min(30, len(raw))):
            row_text = " ".join(str(v) for v in raw.iloc[i].values if v is not None)
            if any(m in row_text for m in self.HEADER_MARKERS):
                header_row = i
                break

        if header_row is None:
            self.errors.append("Cannot find header row in WeChat Excel")
            return []

        # Re-read with proper header
        try:
            df = pd.read_excel(self.file_path, header=header_row, engine="openpyxl")
        except Exception as e:
            self.errors.append(f"Failed to read Excel with header: {e}")
            return []

        return self._process_df(df)

    def _parse_csv(self) -> list[Transaction]:
        """Parse WeChat CSV format."""
        encoding = detect_encoding(self.file_path)

        attempts = [
            ("utf-8", 16), ("utf-8", 17), ("utf-8", 15),
            (encoding, 16), (encoding, 17),
            ("utf-8", 0), (encoding, 0),
        ]

        df = None
        for enc, skip_top in attempts:
            self.errors.clear()
            df = self._read_csv(encoding=enc, skip_rows_top=skip_top, skip_rows_bottom=0)
            if df is not None and not df.empty and len(df.columns) >= 5:
                col_text = " ".join(str(c) for c in df.columns)
                if any(m in col_text for m in self.HEADER_MARKERS):
                    break
            df = None

        if df is None or df.empty:
            self.errors.append("No data found in WeChat file")
            return []

        return self._process_df(df)

    def _process_df(self, df: pd.DataFrame) -> list[Transaction]:
        """Process a WeChat DataFrame (from CSV or Excel) into transactions."""
        # Strip column names
        df.columns = [str(c).strip() for c in df.columns]

        # Rename columns
        rename = {}
        for orig, mapped in self.COL_MAP.items():
            matches = [c for c in df.columns if orig in c]
            if matches and mapped not in rename.values():
                rename[matches[0]] = mapped
        df = df.rename(columns=rename)

        # Strip string columns
        for col in df.select_dtypes(include=["object"]).columns:
            df[col] = df[col].astype(str).str.strip()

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

        # Direction
        direction_str = clean_string(row.get("direction", ""))
        if "支出" in direction_str:
            direction = Direction.EXPENSE
        elif "收入" in direction_str:
            direction = Direction.INCOME
        else:
            direction = Direction.NEUTRAL

        # Amount — may be float already (from Excel) or string with ¥ prefix
        raw_amount = row.get("amount", 0)
        if isinstance(raw_amount, (int, float)):
            amount = abs(float(raw_amount))
        else:
            amount = parse_amount(raw_amount)
        if amount == 0:
            return None

        # Time — may be datetime already (from Excel) or string
        raw_time = row.get("tx_time", "")
        if isinstance(raw_time, datetime):
            tx_time = raw_time
        elif hasattr(raw_time, 'to_pydatetime'):
            tx_time = raw_time.to_pydatetime()
        else:
            tx_time = parse_datetime(clean_string(str(raw_time)))
        if tx_time is None:
            tx_time = datetime.now()

        # Status
        status_str = clean_string(row.get("status", ""))
        if "成功" in status_str or "已支付" in status_str or "已收钱" in status_str or "已转账" in status_str:
            status = TxStatus.SUCCESS
        elif "退款" in status_str:
            status = TxStatus.REFUND
        elif "已关闭" in status_str:
            status = TxStatus.CLOSED
        else:
            status = TxStatus.SUCCESS

        if status == TxStatus.CLOSED:
            return None

        # Payment method — key for account linking
        payment_method = clean_string(row.get("payment_method", ""))
        if payment_method == "/" or payment_method == "nan":
            payment_method = ""
        account_id = None
        if payment_method:
            card_last4 = extract_card_last4(payment_method)
            if card_last4:
                account_id = f"card_{card_last4}"

        note = clean_string(row.get("note", ""))
        if note == "/" or note == "nan":
            note = ""

        return Transaction(
            source=self.source_name,
            source_tx_id=tx_id,
            source_order_id=clean_string(row.get("order_id", "")) or None,
            tx_time=tx_time,
            amount=amount,
            direction=direction,
            counterparty=clean_string(row.get("counterparty", "")) or None,
            description=clean_string(row.get("description", "")) or None,
            payment_method=payment_method or None,
            account_id=account_id,
            status=status,
            raw_data=self._row_to_raw_json(row),
            note=note or None,
        )
