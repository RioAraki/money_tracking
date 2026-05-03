"""Auto-categorization: regex rules first, then LLM inference as fallback."""

from __future__ import annotations

import json
import logging
import re
from typing import Optional

from ..config import AppConfig
from ..models import Transaction

logger = logging.getLogger(__name__)


def _get_all_categories(config: AppConfig) -> list[str]:
    """Extract all category names from config rules."""
    return [rule.category for rule in config.categorization_rules if rule.category]


def _infer_category_llm(
    transactions: list[Transaction],
    categories: list[str],
) -> dict[int, str]:
    """Use OpenAI LLM to infer categories for a batch of transactions.

    Reads OPENAI_API_KEY from environment.
    Returns a dict mapping list index -> inferred category.
    """
    import os

    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        logger.debug("OPENAI_API_KEY not set, skipping LLM inference")
        return {}

    try:
        from openai import OpenAI
    except ImportError:
        logger.debug("openai package not installed, skipping LLM inference")
        return {}

    client = OpenAI(api_key=api_key)

    items = []
    for i, tx in enumerate(transactions):
        parts = []
        if tx.description:
            parts.append(f"描述: {tx.description}")
        if tx.counterparty:
            parts.append(f"对方: {tx.counterparty}")
        if tx.source_category:
            parts.append(f"来源分类: {tx.source_category}")
        if tx.source:
            parts.append(f"来源: {tx.source}")
        parts.append(f"金额: {tx.amount}")
        if tx.direction:
            parts.append(f"方向: {tx.direction.value}")
        items.append(f"[{i}] {' | '.join(parts)}")

    if not items:
        return {}

    categories_str = ", ".join(categories)
    tx_list = "\n".join(items)

    prompt = f"""你是一个个人财务分类助手。请根据交易信息推测每笔交易最可能的分类。

可选分类: {categories_str}

交易列表:
{tx_list}

请返回一个 JSON 对象，key 是交易编号（方括号中的数字），value 是你推测的分类。
只返回 JSON，不要其他内容。如果某笔交易实在无法判断，分类设为 "其他"。

示例格式:
{{"0": "餐饮美食", "1": "交通出行", "2": "其他"}}"""

    try:
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=1024,
        )
        text = response.choices[0].message.content.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        result = json.loads(text)
        valid = set(categories)
        return {
            int(k): v for k, v in result.items()
            if v in valid
        }
    except Exception as e:
        logger.warning("LLM categorization failed: %s", e)
        return {}


def auto_categorize(
    transactions: list[Transaction],
    config: AppConfig,
    use_llm: bool = True,
    llm_batch_size: int = 50,
) -> list[Transaction]:
    """Apply categorization rules to transactions. First match wins.

    If use_llm is True, uncategorized transactions after regex matching
    are sent to LLM for inference (in batches).
    """
    rules = config.categorization_rules
    categories = _get_all_categories(config)

    # Pre-compile patterns
    compiled_rules = []
    for rule in rules:
        patterns = []
        for p in rule.patterns:
            try:
                patterns.append(re.compile(p, re.IGNORECASE))
            except re.error:
                patterns.append(re.compile(re.escape(p), re.IGNORECASE))
        compiled_rules.append((rule.category, rule.subcategory, patterns))

    # Phase 1: regex matching
    uncategorized: list[tuple[int, Transaction]] = []

    for i, tx in enumerate(transactions):
        if tx.category:
            continue  # Already categorized

        text = " ".join(filter(None, [tx.description, tx.counterparty, tx.source_category]))
        if not text:
            continue

        matched = False
        for category, subcategory, patterns in compiled_rules:
            if any(p.search(text) for p in patterns):
                tx.category = category
                if subcategory:
                    tx.subcategory = subcategory
                matched = True
                break

        if not matched:
            uncategorized.append((i, tx))

    # Phase 2: LLM inference for remaining uncategorized
    if use_llm and uncategorized and categories:
        logger.info("LLM inference for %d uncategorized transactions", len(uncategorized))

        for batch_start in range(0, len(uncategorized), llm_batch_size):
            batch = uncategorized[batch_start:batch_start + llm_batch_size]
            batch_txs = [tx for _, tx in batch]

            inferred = _infer_category_llm(batch_txs, categories)

            for local_idx, category in inferred.items():
                if 0 <= local_idx < len(batch):
                    orig_idx, tx = batch[local_idx]
                    tx.category = category
                    logger.debug(
                        "LLM inferred: %s -> %s",
                        tx.description or tx.counterparty,
                        category,
                    )

    return transactions


def auto_tag(transactions: list[Transaction], config: AppConfig) -> list[Transaction]:
    """Apply tag rules to transactions. Multiple tags can match per transaction."""
    if not config.tag_rules:
        return transactions

    compiled = []
    for rule in config.tag_rules:
        patterns = []
        for p in rule.patterns:
            try:
                patterns.append(re.compile(p, re.IGNORECASE))
            except re.error:
                patterns.append(re.compile(re.escape(p), re.IGNORECASE))
        compiled.append((rule.tag, patterns))

    for tx in transactions:
        text = " ".join(filter(None, [tx.description, tx.counterparty, tx.source]))
        if not text:
            continue

        existing = [t.strip() for t in tx.tags.split(",") if t.strip()] if tx.tags else []
        for tag, patterns in compiled:
            if tag not in existing and any(p.search(text) for p in patterns):
                existing.append(tag)
        tx.tags = ",".join(existing) if existing else None

    return transactions
