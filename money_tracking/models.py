"""Pydantic models for transactions and import batches."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class Direction(str, Enum):
    INCOME = "income"
    EXPENSE = "expense"
    NEUTRAL = "neutral"


class TxStatus(str, Enum):
    SUCCESS = "success"
    REFUND = "refund"
    PENDING = "pending"
    CLOSED = "closed"


class Transaction(BaseModel):
    source: str
    source_tx_id: str
    source_order_id: Optional[str] = None
    tx_time: datetime
    post_time: Optional[datetime] = None
    amount: float
    currency: str = "CNY"
    direction: Direction
    counterparty: Optional[str] = None
    description: Optional[str] = None
    payment_method: Optional[str] = None
    account_id: Optional[str] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    source_category: Optional[str] = None
    status: TxStatus = TxStatus.SUCCESS
    refund_amount: float = 0.0
    transfer_pair_id: Optional[str] = None
    is_internal_transfer: bool = False
    is_orphan: bool = False
    reconciled: bool = False
    raw_data: Optional[str] = None
    tags: Optional[str] = None
    note: Optional[str] = None
    import_batch_id: str = ""
    imported_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class ImportBatch(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    filename: str
    source: str
    file_hash: str
    record_count: int = 0
    new_count: int = 0
    duplicate_count: int = 0
    error_count: int = 0
    imported_at: datetime = Field(default_factory=datetime.now)


class CategoryConfig(BaseModel):
    name: str
    parent_name: Optional[str] = None
    icon: Optional[str] = None
    budget_monthly: Optional[float] = None
