"""CMB (招商银行) debit card bank statement PDF parser.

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
    read_file_head,
)


class CMBDebitPDFParser(BaseParser):
    source_name = "cmb_debit"

    # Column x-coordinate boundaries (approximate, based on real PDF analysis)
    COL_BOUNDARIES = {
        "date": (0, 67),
        "currency": (67, 127),
        "amount": (127, 195),
        "balance": (195, 271),
        "summary": (271, 363),
        "counterparty": (363, 600),
    }

    # Page header/footer patterns to filter out
    SKIP_PATTERNS = [
        r"记账日期",
        r"Date",
        r"货币",
        r"Currency",
        r"交易金额",
        r"Amount",
        r"联机余额",
        r"Balance",
        r"交易摘要",
        r"Summary",
        r"对手信息",
        r"Counter",
        r"\d+/\d+",  # page numbers like 1/8
        r"招商银行",
        r"交易流水",
        r"账号",
        r"户名",
        r"开户",
        r"验证码",
        r"温馨提示",
        r"本流水",
        r"仅供参考",
        r"如有疑问",
    ]

    def can_parse(self) -> bool:
        if self.file_path.suffix.lower() != ".pdf":
            return False
        try:
            import pdfplumber
            with pdfplumber.open(self.file_path) as pdf:
                if pdf.pages:
                    text = pdf.pages[0].extract_text() or ""
                    return "招商银行" in text and ("交易流水" in text or "交易金额" in text)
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
                    rows = self._extract_page_rows(page, page_num)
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

    def _extract_page_rows(self, page, page_num: int) -> list[dict]:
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
            # Round y to nearest 2px to group words on same line
            y_key = round(w["top"] / 4) * 4
            if y_key not in row_groups:
                row_groups[y_key] = []
            row_groups[y_key].append(w)

        rows = []
        for y_key in sorted(row_groups.keys()):
            row_words = sorted(row_groups[y_key], key=lambda w: w["x0"])
            row_text = " ".join(w["text"] for w in row_words)

            # Skip headers, footers, and metadata
            if self._is_skip_line(row_text):
                continue

            # Classify words into columns by x position
            row_data = self._classify_columns(row_words)
            if row_data:
                rows.append(row_data)

        return rows

    def _is_skip_line(self, text: str) -> bool:
        """Check if a line is a header/footer/metadata to skip."""
        for pattern in self.SKIP_PATTERNS:
            if re.search(pattern, text):
                return True
        return False

    def _classify_columns(self, words: list[dict]) -> dict | None:
        """Classify words into columns based on x-coordinate."""
        result = {
            "date": "",
            "currency": "",
            "amount": "",
            "balance": "",
            "summary": "",
            "counterparty": "",
        }

        for w in words:
            x_center = (w["x0"] + w["x1"]) / 2
            text = w["text"].strip()

            # Find which column this word belongs to
            for col, (x_min, x_max) in self.COL_BOUNDARIES.items():
                if x_min <= w["x0"] < x_max or x_min < x_center < x_max:
                    if result[col]:
                        result[col] += " " + text
                    else:
                        result[col] = text
                    break
            else:
                # If beyond last column, append to counterparty
                if w["x0"] >= self.COL_BOUNDARIES["counterparty"][0]:
                    if result["counterparty"]:
                        result["counterparty"] += " " + text
                    else:
                        result["counterparty"] = text

        # A valid data row must have a date, amount, or counterparty
        # (counterparty-only rows are continuation lines merged later)
        return result if result["date"] or result["amount"] or result["counterparty"] else None

    @staticmethod
    def _has_chinese(text: str) -> bool:
        """Check if text contains Chinese characters."""
        return bool(re.search(r"[\u4e00-\u9fff]", text))

    def _merge_multiline(self, rows: list[dict]) -> list[dict]:
        """Merge multi-line records (counterparty info spans multiple lines).

        Handles the case where a counterparty name (e.g. 博时基金管理有限公司)
        appears on a line ABOVE the transaction date row in the PDF.  We detect
        this by checking: continuation line has only counterparty text with
        Chinese characters, and the current record already has a counterparty.
        In that case we buffer it and prepend to the NEXT date row.
        """
        records = []
        current = None
        pending_counterparty = ""

        for row in rows:
            date_str = row["date"].strip()
            is_new = bool(re.match(r"\d{4}-\d{2}-\d{2}", date_str))

            if is_new:
                if current is not None:
                    records.append(current)
                current = row.copy()
                # Apply buffered counterparty from a preceding continuation line
                if pending_counterparty:
                    if not current["counterparty"]:
                        current["counterparty"] = pending_counterparty
                    else:
                        current["counterparty"] = pending_counterparty + " " + current["counterparty"]
                    pending_counterparty = ""
            elif current is not None:
                # Continuation line
                cp = row["counterparty"].strip()
                has_only_counterparty = (
                    cp
                    and not row["amount"].strip()
                    and not row["date"].strip()
                )

                if (has_only_counterparty
                        and current["counterparty"]
                        and self._has_chinese(cp)):
                    # Chinese company name on its own line while the current
                    # record already has a counterparty — likely belongs to
                    # the NEXT transaction row in the PDF.
                    pending_counterparty = cp
                else:
                    # Normal continuation — append to current record
                    if cp:
                        if current["counterparty"]:
                            current["counterparty"] += " " + cp
                        else:
                            current["counterparty"] = cp
                    if row["summary"] and not current["summary"]:
                        current["summary"] = row["summary"]

        if current is not None:
            records.append(current)

        return records

    def _record_to_transaction(self, rec: dict) -> Transaction | None:
        """Convert an extracted record to a Transaction."""
        date_str = rec["date"].strip()
        if not re.match(r"\d{4}-\d{2}-\d{2}", date_str):
            return None

        # Parse date
        try:
            tx_time = datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            return None

        # Parse amount — negative = expense, positive = income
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

        tx_id = generate_tx_id_from_hash(
            date_str, amount_str, summary, counterparty, "cmb_debit"
        )

        return Transaction(
            source=self.source_name,
            source_tx_id=tx_id,
            tx_time=tx_time,
            amount=amount,
            direction=direction,
            counterparty=counterparty or None,
            description=summary or None,
            account_id="cmb_debit",
            status=TxStatus.SUCCESS,
            raw_data=str(rec),
        )
