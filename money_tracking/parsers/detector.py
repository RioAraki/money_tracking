"""Auto-detect file format and return appropriate parser."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from .base import BaseParser
from .utils import read_file_head


def detect_parser(file_path: str | Path) -> Optional[BaseParser]:
    """Auto-detect file format and return the appropriate parser instance."""
    file_path = Path(file_path)
    suffix = file_path.suffix.lower()

    # Excel files → WeChat (only known Excel source)
    if suffix == ".xlsx":
        from .wechat import WeChatParser
        parser = WeChatParser(file_path)
        if parser.can_parse():
            return parser
        return None

    # PDF → try specific parsers in order
    if suffix == ".pdf":
        from .cmb_debit_pdf import CMBDebitPDFParser
        parser = CMBDebitPDFParser(file_path)
        if parser.can_parse():
            return parser

        from .abc_pdf import ABCBankPDFParser
        parser = ABCBankPDFParser(file_path)
        if parser.can_parse():
            return parser

        from .cmb_credit import CMBCreditParser
        parser = CMBCreditParser(file_path)
        if parser.can_parse():
            return parser
        return None

    if suffix != ".csv":
        return None

    # CSV files — try each parser in priority order
    # Meituan before WeChat because Meituan data contains "微信支付" as payment method
    from .alipay import AlipayParser
    from .meituan import MeituanParser
    from .wechat import WeChatParser

    parsers_to_try = [
        AlipayParser(file_path),
        MeituanParser(file_path),
        WeChatParser(file_path),
    ]

    try:
        from .cmb_credit import CMBCreditParser
        parsers_to_try.append(CMBCreditParser(file_path))
    except ImportError:
        pass

    try:
        from .bank_statement import BankStatementParser
        parsers_to_try.append(BankStatementParser(file_path))
    except ImportError:
        pass

    for parser in parsers_to_try:
        try:
            if parser.can_parse():
                return parser
        except Exception:
            continue

    return None
