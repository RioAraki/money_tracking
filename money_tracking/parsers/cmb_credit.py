"""CMB (招商银行) credit card parser — CSV and PDF support."""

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


class CMBCreditParser(BaseParser):
    source_name = "cmb_credit"

    # CMB credit card CSV columns vary; common ones:
    COL_MAP = {
        "交易日期": "tx_date",
        "交易日": "tx_date",
        "记账日期": "post_date",
        "记账日": "post_date",
        "交易摘要": "description",
        "摘要": "description",
        "交易金额": "amount",
        "金额": "amount",
        "人民币金额": "amount_cny",
        "卡号末四位": "card_last4",
        "卡号": "card_last4",
        "交易类型": "tx_type",
        "商户名称": "counterparty",
        "商户": "counterparty",
    }

    def can_parse(self) -> bool:
        if self.file_path.suffix.lower() == ".pdf":
            return self._can_parse_pdf()
        head = read_file_head(self.file_path)
        return ("招商银行" in head and "信用卡" in head) or "记账日" in head

    def _can_parse_pdf(self) -> bool:
        try:
            import pdfplumber
            with pdfplumber.open(self.file_path) as pdf:
                if pdf.pages:
                    text = pdf.pages[0].extract_text() or ""
                    # Require 招商银行 to avoid matching other banks that mention 信用卡
                    return "招商银行" in text and ("信用卡" in text or "记账日" in text)
        except Exception:
            pass
        return False

    def parse(self) -> list[Transaction]:
        if self.file_path.suffix.lower() == ".pdf":
            return self._parse_pdf()
        return self._parse_csv()

    def _parse_csv(self) -> list[Transaction]:
        encoding = detect_encoding(self.file_path)
        df = self._read_csv(encoding=encoding)
        if df is None or df.empty:
            self.errors.append("No data in CMB credit CSV")
            return []

        rename = {}
        for orig, mapped in self.COL_MAP.items():
            matches = [c for c in df.columns if orig in c]
            if matches and mapped not in rename.values():
                rename[matches[0]] = mapped
        df = df.rename(columns=rename)

        transactions = []
        for idx, row in df.iterrows():
            try:
                tx = self._parse_csv_row(row)
                if tx:
                    transactions.append(tx)
            except Exception as e:
                self.errors.append(f"Row {idx}: {e}")
        return transactions

    def _parse_csv_row(self, row: pd.Series) -> Transaction | None:
        # CMB credit has no native transaction ID — generate from hash
        tx_date = clean_string(row.get("tx_date", ""))
        description = clean_string(row.get("description", ""))
        amount_str = row.get("amount", row.get("amount_cny", 0))
        amount = parse_amount(amount_str)

        if amount == 0:
            return None

        tx_id = generate_tx_id_from_hash(tx_date, description, amount, self.source_name)

        # Parse date — CMB often uses MMDD format needing year inference
        tx_time = self._parse_cmb_date(tx_date)
        post_date = clean_string(row.get("post_date", ""))
        post_time = self._parse_cmb_date(post_date) if post_date else None

        # Direction: CMB credit expenses are positive, payments/refunds negative
        raw_amount = str(amount_str).strip().replace(",", "").replace("¥", "").replace("￥", "")
        if raw_amount.startswith("-"):
            direction = Direction.INCOME  # refund/payment
        else:
            direction = Direction.EXPENSE

        return Transaction(
            source=self.source_name,
            source_tx_id=tx_id,
            tx_time=tx_time,
            post_time=post_time,
            amount=amount,
            direction=direction,
            counterparty=clean_string(row.get("counterparty", "")) or None,
            description=description or None,
            account_id="cmb_credit",
            status=TxStatus.SUCCESS,
            raw_data=self._row_to_raw_json(row),
        )

    def _parse_pdf(self) -> list[Transaction]:
        """Parse CMB credit card PDF statement."""
        try:
            import pdfplumber
        except ImportError:
            self.errors.append("pdfplumber not installed; cannot parse PDF")
            return []

        transactions = []
        try:
            with pdfplumber.open(self.file_path) as pdf:
                for page in pdf.pages:
                    tables = page.extract_tables()
                    for table in tables:
                        if not table:
                            continue
                        # Try to find header row
                        header_idx = None
                        for i, row in enumerate(table):
                            row_text = " ".join(str(c) for c in row if c)
                            if "交易日" in row_text or "记账日" in row_text:
                                header_idx = i
                                break

                        if header_idx is None:
                            continue

                        headers = [clean_string(c) for c in table[header_idx]]
                        for row in table[header_idx + 1:]:
                            if not row or all(not c for c in row):
                                continue
                            try:
                                tx = self._parse_pdf_row(headers, row)
                                if tx:
                                    transactions.append(tx)
                            except Exception as e:
                                self.errors.append(f"PDF row error: {e}")
        except Exception as e:
            self.errors.append(f"PDF parse error: {e}")

        return transactions

    def _parse_pdf_row(self, headers: list[str], row: list) -> Transaction | None:
        data = {}
        for h, v in zip(headers, row):
            data[h] = clean_string(v) if v else ""

        # Find relevant fields
        tx_date = ""
        description = ""
        amount = 0.0
        counterparty = ""

        for key, val in data.items():
            if "交易日" in key:
                tx_date = val
            elif "摘要" in key or "描述" in key:
                description = val
            elif "金额" in key:
                amount = parse_amount(val)
            elif "商户" in key:
                counterparty = val

        if amount == 0:
            return None

        tx_id = generate_tx_id_from_hash(tx_date, description, amount, "cmb_credit_pdf")
        tx_time = self._parse_cmb_date(tx_date)

        return Transaction(
            source=self.source_name,
            source_tx_id=tx_id,
            tx_time=tx_time,
            amount=amount,
            direction=Direction.EXPENSE,
            counterparty=counterparty or None,
            description=description or None,
            account_id="cmb_credit",
            status=TxStatus.SUCCESS,
            raw_data=str(data),
        )

    @staticmethod
    def _parse_cmb_date(date_str: str) -> datetime:
        """Parse CMB date formats: MMDD, MM/DD, YYYY-MM-DD, etc."""
        s = date_str.strip().replace("/", "")
        # Try full datetime first
        dt = parse_datetime(date_str)
        if dt:
            return dt

        # MMDD format → infer year
        if len(s) == 4 and s.isdigit():
            month = int(s[:2])
            day = int(s[2:])
            year = datetime.now().year
            try:
                return datetime(year, month, day)
            except ValueError:
                pass

        return datetime.now()
