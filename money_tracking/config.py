"""YAML config loader with pydantic validation."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field


class AccountConfig(BaseModel):
    id: str
    name: str
    type: str  # debit, credit, ewallet, platform
    bank: Optional[str] = None
    card_last4: Optional[str] = None
    keywords: list[str] = Field(default_factory=list)


class TransferDetectionConfig(BaseModel):
    keywords: list[str] = Field(default_factory=list)
    self_counterparty: list[str] = Field(default_factory=list)
    match_window_hours: int = 2
    amount_tolerance: float = 0.01


class CategorizationRule(BaseModel):
    category: str
    subcategory: Optional[str] = None
    patterns: list[str] = Field(default_factory=list)


class TagRule(BaseModel):
    tag: str
    patterns: list[str] = Field(default_factory=list)


class FileSignatureConfig(BaseModel):
    signatures: list[str] = Field(default_factory=list)
    encoding: str = "utf-8"
    skip_rows_top: int = 0
    skip_rows_bottom: int = 0


class BankStatementConfig(BaseModel):
    abc: FileSignatureConfig = Field(default_factory=FileSignatureConfig)
    icbc: FileSignatureConfig = Field(default_factory=FileSignatureConfig)
    cmb_debit: FileSignatureConfig = Field(default_factory=FileSignatureConfig)


class FileDetectionConfig(BaseModel):
    alipay: FileSignatureConfig = Field(default_factory=FileSignatureConfig)
    wechat: FileSignatureConfig = Field(default_factory=FileSignatureConfig)
    cmb_credit: FileSignatureConfig = Field(default_factory=FileSignatureConfig)
    bank_statement: BankStatementConfig = Field(default_factory=BankStatementConfig)
    meituan: FileSignatureConfig = Field(default_factory=FileSignatureConfig)


class PathsConfig(BaseModel):
    raw_data_dir: str = "data/raw"
    archive_dir: str = "data/archive"
    database: str = "data/money_tracking.db"


class AppConfig(BaseModel):
    paths: PathsConfig = Field(default_factory=PathsConfig)
    accounts: list[AccountConfig] = Field(default_factory=list)
    transfer_detection: TransferDetectionConfig = Field(default_factory=TransferDetectionConfig)
    categorization_rules: list[CategorizationRule] = Field(default_factory=list)
    tag_rules: list[TagRule] = Field(default_factory=list)
    file_detection: FileDetectionConfig = Field(default_factory=FileDetectionConfig)
    # Categories whose transactions are shown but excluded from spending stats
    # by default on import. The user can still un-exclude any row manually.
    default_exclude_categories: list[str] = Field(default_factory=list)


def _find_config_path() -> Path:
    """Search for config.yaml from project root."""
    # Try current directory, then parent directories
    check = Path.cwd()
    for _ in range(5):
        candidate = check / "config.yaml"
        if candidate.exists():
            return candidate
        check = check.parent
    # Fallback: relative to this file's package
    pkg_root = Path(__file__).resolve().parent.parent
    return pkg_root / "config.yaml"


def load_config(config_path: Optional[str] = None) -> AppConfig:
    """Load and validate config from YAML file."""
    if config_path:
        path = Path(config_path)
    else:
        env_path = os.environ.get("MONEY_TRACKING_CONFIG")
        path = Path(env_path) if env_path else _find_config_path()

    if not path.exists():
        return AppConfig()

    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}

    # Normalize bank_statement sub-configs into FileSignatureConfig
    fd = raw.get("file_detection", {})
    bs = fd.get("bank_statement", {})
    if isinstance(bs, dict):
        for key in ("abc", "icbc", "cmb_debit"):
            if key in bs and isinstance(bs[key], dict):
                bs[key] = FileSignatureConfig(**bs[key])
        fd["bank_statement"] = BankStatementConfig(**bs)

    for platform in ("alipay", "wechat", "cmb_credit", "meituan"):
        if platform in fd and isinstance(fd[platform], dict):
            fd[platform] = FileSignatureConfig(**fd[platform])

    if fd:
        raw["file_detection"] = FileDetectionConfig(**fd)

    return AppConfig(**raw)


# Singleton
_config: Optional[AppConfig] = None


def get_config(config_path: Optional[str] = None) -> AppConfig:
    """Get or load singleton config."""
    global _config
    if _config is None:
        _config = load_config(config_path)
    return _config


def reset_config():
    """Reset singleton (for testing)."""
    global _config
    _config = None
