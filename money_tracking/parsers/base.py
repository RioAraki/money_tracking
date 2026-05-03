"""Abstract base parser."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

import pandas as pd

from ..models import Transaction


class BaseParser(ABC):
    """Base class for all platform parsers."""

    source_name: str = ""

    def __init__(self, file_path: str | Path):
        self.file_path = Path(file_path)
        self.errors: list[str] = []

    @abstractmethod
    def parse(self) -> list[Transaction]:
        """Parse file and return list of Transaction objects."""
        ...

    @abstractmethod
    def can_parse(self) -> bool:
        """Check if this parser can handle the given file."""
        ...

    def _read_csv(
        self,
        encoding: str = "utf-8",
        skip_rows_top: int = 0,
        skip_rows_bottom: int = 0,
        **kwargs,
    ) -> Optional[pd.DataFrame]:
        """Read CSV with common pre-processing."""
        try:
            # Read all lines first to handle skip_rows_bottom
            with open(self.file_path, "r", encoding=encoding, errors="replace") as f:
                lines = f.readlines()

            if skip_rows_bottom > 0:
                lines = lines[:len(lines) - skip_rows_bottom]

            if skip_rows_top > 0:
                lines = lines[skip_rows_top:]

            if not lines:
                return None

            from io import StringIO
            content = "".join(lines)
            df = pd.read_csv(StringIO(content), **kwargs)
            # Strip whitespace from column names
            df.columns = [str(c).strip() for c in df.columns]
            # Strip whitespace from string columns
            for col in df.select_dtypes(include=["object"]).columns:
                df[col] = df[col].astype(str).str.strip()
            return df
        except Exception as e:
            self.errors.append(f"Failed to read CSV: {e}")
            return None

    def _row_to_raw_json(self, row: pd.Series) -> str:
        """Convert a DataFrame row to JSON string for raw_data field."""
        d = {}
        for k, v in row.items():
            val = v
            if pd.isna(v):
                val = None
            else:
                val = str(v)
            d[str(k)] = val
        return json.dumps(d, ensure_ascii=False)
