"""Shared test fixtures."""

import os
import sys
import tempfile
from pathlib import Path

import pytest

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from money_tracking.config import reset_config
from money_tracking.database import get_connection, init_db


@pytest.fixture
def tmp_db():
    """Create a temporary database for testing."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)
    conn = get_connection(db_path)
    init_db(conn)
    yield conn, db_path
    conn.close()
    db_path.unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def clean_config():
    """Reset singleton config between tests."""
    reset_config()
    yield
    reset_config()


@pytest.fixture
def sample_dir():
    """Path to sample data files."""
    return Path(__file__).resolve().parent.parent / "data" / "samples"
