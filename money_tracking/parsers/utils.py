"""Shared parser utilities: encoding detection, amount/date parsing."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

import chardet


def detect_encoding(file_path: str | Path, sample_size: int = 4096) -> str:
    """Detect file encoding using chardet."""
    with open(file_path, "rb") as f:
        raw = f.read(sample_size)
    result = chardet.detect(raw)
    encoding = result.get("encoding", "utf-8") or "utf-8"
    # chardet sometimes returns 'GB2312' for GBK files
    if encoding.lower() in ("gb2312", "gbk", "gb18030"):
        return "gbk"
    return encoding


def read_file_head(file_path: str | Path, size: int = 4096) -> str:
    """Read first N bytes of file, trying multiple encodings."""
    raw = Path(file_path).read_bytes()[:size]
    for enc in ("utf-8", "gbk", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1")


def file_hash(file_path: str | Path) -> str:
    """SHA256 hash of file contents."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_amount(value: str | float) -> float:
    """Parse amount string to positive float. Handles Chinese formats."""
    if isinstance(value, (int, float)):
        return abs(float(value))
    s = str(value).strip()
    # Remove currency symbols, commas, spaces
    s = re.sub(r'[¥￥,，\s]', '', s)
    if not s or s == '-':
        return 0.0
    return abs(float(s))


def parse_datetime(value: str, formats: Optional[list[str]] = None) -> Optional[datetime]:
    """Try multiple datetime formats."""
    if not value or not str(value).strip():
        return None
    s = str(value).strip()
    if formats is None:
        formats = [
            "%Y-%m-%d %H:%M:%S",
            "%Y/%m/%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y/%m/%d %H:%M",
            "%Y-%m-%d",
            "%Y/%m/%d",
            "%Y%m%d",
            "%m/%d",
        ]
    for fmt in formats:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def clean_string(value) -> str:
    """Clean whitespace and special chars from string fields."""
    if value is None:
        return ""
    s = str(value).strip()
    s = s.replace('\t', ' ').replace('\r', '').replace('\n', ' ')
    # Collapse multiple spaces
    s = re.sub(r'\s+', ' ', s)
    return s


def extract_card_last4(payment_method: str) -> Optional[str]:
    """Extract last 4 digits of card from payment method string.

    Examples: '招商银行信用卡(4321)' → '4321'
    """
    if not payment_method:
        return None
    m = re.search(r'[(\(](\d{4})[)\)]', payment_method)
    return m.group(1) if m else None


def generate_tx_id_from_hash(*fields) -> str:
    """Generate a deterministic transaction ID from fields (for platforms without native IDs)."""
    combined = "|".join(str(f) for f in fields)
    return hashlib.md5(combined.encode()).hexdigest()[:16]
