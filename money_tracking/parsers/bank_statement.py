"""Bank statement parser for ABC, ICBC, CMB debit cards."""

from __future__ import annotations

from datetime import datetime

import pandas as pd

from ..models import Direction, Transaction, TxStatus
from .base import BaseParser
from .utils import (
    clean_string,
    detect_encoding,
    generate_tx_id_from_hash,
    parse_amount,
    parse_datetime,
    read_file_head,
)


class BankStatementParser(BaseParser):
    source_name = "bank_statement"

    # Map bank detection to source names
    BANK_SIGNATURES = {
        "abc": (["农业银行", "中国农业银行", "ABC"], "abc"),
        "icbc": (["工商银行", "中国工商银行", "ICBC"], "icbc"),
        "cmb_debit": (["招商银行", "一卡通", "CMB"], "cmb_debit"),
    }

    COMMON_COL_MAP = {
        "交易日期": "tx_date",
        "交易时间": "tx_time",
        "日期": "tx_date",
        "时间": "tx_time",
        "摘要": "description",
        "交易摘要": "description",
        "备注": "note",
        "对方户名": "counterparty",
        "对方账号": "counterparty_account",
        "交易金额": "amount",
        "金额": "amount",
        "发生额": "amount",
        "收入": "income_amount",
        "支出": "expense_amount",
        "收入金额": "income_amount",
        "支出金额": "expense_amount",
        "余额": "balance",
        "账户余额": "balance",
        "交易类型": "tx_type",
        "币种": "currency",
    }

    def __init__(self, file_path):
        super().__init__(file_path)
        self._detected_bank = None

    def can_parse(self) -> bool:
        head = read_file_head(self.file_path)
        for bank_key, (signatures, _) in self.BANK_SIGNATURES.items():
            if any(sig in head for sig in signatures):
                self._detected_bank = bank_key
                return True
        # Also check column patterns typical of bank statements
        if "余额" in head and ("收入" in head or "支出" in head):
            self._detected_bank = "unknown_bank"
            return True
        return False

    def parse(self) -> list[Transaction]:
        encoding = detect_encoding(self.file_path)
        df = self._read_csv(encoding=encoding)

        if df is None or df.empty:
            # Try GBK
            df = self._read_csv(encoding="gbk")
            if df is None or df.empty:
                self.errors.append("No data in bank statement")
                return []

        # Detect bank from content if not yet detected
        if self._detected_bank is None:
            self.can_parse()

        bank_source = "abc"  # default
        for bank_key, (_, source_name) in self.BANK_SIGNATURES.items():
            if self._detected_bank == bank_key:
                bank_source = source_name
                break

        self.source_name = bank_source

        rename = {}
        for orig, mapped in self.COMMON_COL_MAP.items():
            matches = [c for c in df.columns if orig in c]
            if matches and mapped not in rename.values():
                rename[matches[0]] = mapped
        df = df.rename(columns=rename)

        transactions = []
        for idx, row in df.iterrows():
            try:
                tx = self._parse_row(row, bank_source)
                if tx:
                    transactions.append(tx)
            except Exception as e:
                self.errors.append(f"Row {idx}: {e}")

        return transactions

    def _parse_row(self, row: pd.Series, bank_source: str) -> Transaction | None:
        # Determine amount and direction
        income_amt = parse_amount(row.get("income_amount", 0))
        expense_amt = parse_amount(row.get("expense_amount", 0))
        general_amt = parse_amount(row.get("amount", 0))

        if income_amt > 0:
            amount = income_amt
            direction = Direction.INCOME
        elif expense_amt > 0:
            amount = expense_amt
            direction = Direction.EXPENSE
        elif general_amt > 0:
            # Try to infer from sign or description
            raw_val = str(row.get("amount", ""))
            if raw_val.strip().startswith("-"):
                direction = Direction.EXPENSE
            else:
                direction = Direction.INCOME
            amount = general_amt
        else:
            return None

        # Parse date/time
        date_str = clean_string(row.get("tx_date", ""))
        time_str = clean_string(row.get("tx_time", ""))
        if time_str and time_str != "nan":
            full_str = f"{date_str} {time_str}"
        else:
            full_str = date_str

        tx_time = parse_datetime(full_str)
        if tx_time is None:
            tx_time = datetime.now()

        description = clean_string(row.get("description", ""))
        counterparty = clean_string(row.get("counterparty", ""))
        note = clean_string(row.get("note", ""))

        tx_id = generate_tx_id_from_hash(
            date_str, description, amount, direction.value, bank_source
        )

        return Transaction(
            source=bank_source,
            source_tx_id=tx_id,
            tx_time=tx_time,
            amount=amount,
            direction=direction,
            counterparty=counterparty or None,
            description=description or None,
            account_id=bank_source,
            status=TxStatus.SUCCESS,
            raw_data=self._row_to_raw_json(row),
            note=note or None,
        )
