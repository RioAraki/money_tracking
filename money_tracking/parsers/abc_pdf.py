"""ABC (农业银行) bank statement PDF parser.

Uses word-level extraction with pdfplumber since the PDF has no table borders.
Handles multi-line records where counterparty info spans multiple lines.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from ..models import Direction, Transaction, TxStatus
from .base import BaseParser
from .utils import (
    clean_string,
    generate_tx_id_from_hash,
)


class ABCBankPDFParser(BaseParser):
    source_name = "abc"

    # Column x-coordinate boundaries (based on real ABC PDF word positions)
    COL_BOUNDARIES = {
        "date": (48, 95),        # 交易日期 (YYYYMMDD)
        "time": (95, 135),       # 交易时间 (HHMMSS)
        "summary": (135, 176),   # 交易摘要
        "amount": (176, 217),    # 交易金额 (signed)
        "balance": (217, 257),   # 账户余额
        "counterparty": (257, 310),  # 对方信息
        "marker": (310, 355),    # 标志 (reference)
        "channel": (355, 395),   # 交易渠道
        "remark": (395, 700),    # 交易附言
    }

    # Page header/footer patterns to skip
    SKIP_PATTERNS = [
        r"中国农业银行",
        r"农业银行",
        r"客户姓名",
        r"币种",
        r"起止期间",
        r"交易流水号",
        r"交易日期",
        r"交易时间",
        r"交易摘要",
        r"交易金额",
        r"账户余额",
        r"对方信息",
        r"交易渠道",
        r"交易附言",
        r"钞汇标识",
        r"账\s*号",
        r"\d+/\d+",  # page numbers
        r"标\s*志",
    ]

    def can_parse(self) -> bool:
        if self.file_path.suffix.lower() != ".pdf":
            return False
        try:
            import pdfplumber
            with pdfplumber.open(self.file_path) as pdf:
                if pdf.pages:
                    text = pdf.pages[0].extract_text() or ""
                    return "农业银行" in text and ("交易" in text or "账户余额" in text)
        except Exception:
            pass
        return False

    def parse(self) -> list[Transaction]:
        try:
            import pdfplumber
        except ImportError:
            self.errors.append("pdfplumber not installed")
            return []

        all_rows = []
        try:
            with pdfplumber.open(self.file_path) as pdf:
                for page_num, page in enumerate(pdf.pages):
                    rows = self._extract_page_rows(page)
                    all_rows.extend(rows)
        except Exception as e:
            self.errors.append(f"PDF parse error: {e}")
            return []

        # Merge multi-line records
        records = self._merge_multiline(all_rows)

        # Convert to transactions
        transactions = []
        for rec in records:
            try:
                tx = self._record_to_transaction(rec)
                if tx:
                    transactions.append(tx)
            except Exception as e:
                self.errors.append(f"Record error: {e}")

        return transactions

    def _extract_page_rows(self, page) -> list[dict]:
        """Extract rows from a page using word-level positioning."""
        words = page.extract_words(
            x_tolerance=3,
            y_tolerance=3,
            keep_blank_chars=True,
        )

        if not words:
            return []

        # Group words by y-coordinate (same row)
        row_groups = {}
        for w in words:
            y_key = round(w["top"] / 4) * 4
            if y_key not in row_groups:
                row_groups[y_key] = []
            row_groups[y_key].append(w)

        rows = []
        for y_key in sorted(row_groups.keys()):
            row_words = sorted(row_groups[y_key], key=lambda w: w["x0"])
            row_text = " ".join(w["text"] for w in row_words)

            if self._is_skip_line(row_text):
                continue

            row_data = self._classify_columns(row_words)
            if row_data:
                rows.append(row_data)

        return rows

    def _is_skip_line(self, text: str) -> bool:
        for pattern in self.SKIP_PATTERNS:
            if re.search(pattern, text):
                return True
        return False

    def _classify_columns(self, words: list[dict]) -> dict | None:
        result = {k: "" for k in self.COL_BOUNDARIES}

        for w in words:
            x_center = (w["x0"] + w["x1"]) / 2
            text = w["text"].strip()

            for col, (x_min, x_max) in self.COL_BOUNDARIES.items():
                if x_min <= w["x0"] < x_max or x_min < x_center < x_max:
                    if result[col]:
                        result[col] += " " + text
                    else:
                        result[col] = text
                    break
            else:
                # Beyond last column → append to remark
                if w["x0"] >= self.COL_BOUNDARIES["remark"][0]:
                    if result["remark"]:
                        result["remark"] += " " + text
                    else:
                        result["remark"] = text

        return result if result["date"] or result["amount"] or result["counterparty"] else None

    def _merge_multiline(self, rows: list[dict]) -> list[dict]:
        """Merge multi-line records where counterparty/remark span multiple lines."""
        records = []
        current = None

        for row in rows:
            date_str = row["date"].strip()
            is_new = bool(re.match(r"\d{8}", date_str))

            if is_new:
                if current is not None:
                    records.append(current)
                current = row.copy()
            elif current is not None:
                # Continuation line — append counterparty and remark
                cp = row["counterparty"].strip()
                if cp:
                    if current["counterparty"]:
                        current["counterparty"] += " " + cp
                    else:
                        current["counterparty"] = cp
                rm = row["remark"].strip()
                if rm:
                    if current["remark"]:
                        current["remark"] += " " + rm
                    else:
                        current["remark"] = rm
                if row["summary"].strip() and not current["summary"].strip():
                    current["summary"] = row["summary"]

        if current is not None:
            records.append(current)

        return records

    def _record_to_transaction(self, rec: dict) -> Transaction | None:
        date_str = rec["date"].strip()
        if not re.match(r"\d{8}", date_str):
            return None

        # Parse date + time
        time_str = rec["time"].strip()
        try:
            if time_str and len(time_str) == 6:
                tx_time = datetime.strptime(f"{date_str}{time_str}", "%Y%m%d%H%M%S")
            else:
                tx_time = datetime.strptime(date_str, "%Y%m%d")
        except ValueError:
            return None

        # Parse amount (signed: negative = expense)
        amount_str = rec["amount"].strip().replace(",", "").replace(" ", "")
        if not amount_str:
            return None

        try:
            amount_val = float(amount_str)
        except ValueError:
            return None

        if amount_val == 0:
            return None

        if amount_val < 0:
            direction = Direction.EXPENSE
        else:
            direction = Direction.INCOME
        amount = abs(amount_val)

        summary = clean_string(rec["summary"])
        counterparty = clean_string(rec["counterparty"])
        remark = clean_string(rec["remark"])

        # Use summary + remark for a richer description
        description = summary
        if remark and remark != "nan":
            description = f"{summary} {remark}".strip() if summary else remark

        tx_id = generate_tx_id_from_hash(
            date_str, time_str, amount_str, summary, counterparty, "abc"
        )

        return Transaction(
            source=self.source_name,
            source_tx_id=tx_id,
            tx_time=tx_time,
            amount=amount,
            direction=direction,
            counterparty=counterparty or None,
            description=description or None,
            account_id="abc_salary",
            status=TxStatus.SUCCESS,
            raw_data=str(rec),
        )
