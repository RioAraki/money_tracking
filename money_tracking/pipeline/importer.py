"""Main import orchestrator: detect → parse → dedup → categorize → store → archive."""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path
from typing import Optional

from ..config import get_config
from ..database import (
    batch_insert_transactions,
    get_connection,
    get_db_path,
    init_db,
    insert_batch,
    update_batch,
)
from ..models import ImportBatch, Transaction
from ..parsers.detector import detect_parser
from .categorizer import auto_categorize, auto_tag
from .dedup import deduplicate
from .transfer_detector import detect_transfers
from ..parsers.utils import file_hash


def import_file(
    file_path: str | Path,
    config_path: Optional[str] = None,
    archive: bool = True,
) -> ImportBatch:
    """Import a single file through the full pipeline."""
    file_path = Path(file_path)
    if not file_path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")

    cfg = get_config(config_path)
    db_path = get_db_path(config_path)
    conn = get_connection(db_path)
    init_db(conn)

    # Create import batch
    fhash = file_hash(file_path)
    batch = ImportBatch(
        filename=file_path.name,
        source="unknown",
        file_hash=fhash,
    )

    # Check if file already imported
    existing = conn.execute(
        "SELECT id FROM import_batches WHERE file_hash = ?", (fhash,)
    ).fetchone()
    if existing:
        print(f"  File already imported (hash match): {file_path.name}")
        batch.duplicate_count = -1  # Signal: entire file is duplicate
        return batch

    # Detect parser
    parser = detect_parser(file_path)
    if parser is None:
        raise ValueError(f"Cannot detect file format: {file_path.name}")

    batch.source = parser.source_name
    print(f"  Detected format: {parser.source_name}")

    # Parse
    transactions = parser.parse()
    if parser.errors:
        for err in parser.errors:
            print(f"  Parse warning: {err}")

    batch.record_count = len(transactions)
    print(f"  Parsed {len(transactions)} transactions")

    if not transactions:
        insert_batch(conn, batch)
        return batch

    # Set batch ID on all transactions
    for tx in transactions:
        tx.import_batch_id = batch.id

    # Dedup against existing DB
    transactions = deduplicate(conn, transactions)

    # Auto-categorize and tag
    transactions = auto_categorize(transactions, cfg)
    transactions = auto_tag(transactions, cfg)

    # Insert
    new_count, dup_count = batch_insert_transactions(conn, transactions)
    batch.new_count = new_count
    batch.duplicate_count = dup_count
    batch.error_count = len(parser.errors)

    insert_batch(conn, batch)
    print(f"  Imported: {new_count} new, {dup_count} duplicates")

    # Default-exclude configured categories (shown but not counted in stats).
    # Only touches rows from this batch; user can un-exclude any row manually.
    if new_count > 0 and cfg.default_exclude_categories:
        placeholders = ",".join("?" for _ in cfg.default_exclude_categories)
        cur = conn.execute(
            f"""UPDATE transactions SET is_excluded=1
                WHERE import_batch_id=? AND COALESCE(is_excluded, 0)=0
                  AND category IN ({placeholders})""",
            (batch.id, *cfg.default_exclude_categories),
        )
        conn.commit()
        if cur.rowcount:
            print(f"  Default-excluded {cur.rowcount} transactions "
                  f"(categories: {', '.join(cfg.default_exclude_categories)})")

    # Transfer detection (runs on all DB data)
    detect_transfers(conn, cfg)

    # Archive
    if archive and new_count > 0:
        _archive_file(file_path, cfg)

    conn.close()
    return batch


def import_directory(
    dir_path: Optional[str | Path] = None,
    config_path: Optional[str] = None,
) -> list[ImportBatch]:
    """Import all files in the raw data directory."""
    cfg = get_config(config_path)
    if dir_path is None:
        from ..config import _find_config_path
        project_root = _find_config_path().parent
        dir_path = project_root / cfg.paths.raw_data_dir
    dir_path = Path(dir_path)

    results = []
    files = sorted(dir_path.glob("*"))
    importable = [f for f in files if f.suffix.lower() in (".csv", ".pdf", ".xlsx") and f.is_file()]

    if not importable:
        print(f"No importable files found in {dir_path}")
        return results

    print(f"Found {len(importable)} files to import")

    for fp in importable:
        print(f"\nProcessing: {fp.name}")
        try:
            batch = import_file(fp, config_path)
            results.append(batch)
        except Exception as e:
            print(f"  ERROR: {e}")

    return results


def _archive_file(file_path: Path, cfg):
    """Move processed file to archive directory."""
    from ..config import _find_config_path
    project_root = _find_config_path().parent
    archive_base = project_root / cfg.paths.archive_dir

    month_dir = archive_base / datetime.now().strftime("%Y-%m")
    month_dir.mkdir(parents=True, exist_ok=True)
    dest = month_dir / file_path.name

    # Handle name collision
    if dest.exists():
        stem = file_path.stem
        suffix = file_path.suffix
        dest = month_dir / f"{stem}_{datetime.now().strftime('%H%M%S')}{suffix}"

    shutil.move(str(file_path), str(dest))
    print(f"  Archived to: {dest}")
