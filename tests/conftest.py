import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import history


@pytest.fixture(autouse=True)
def temp_database(tmp_path, monkeypatch):
    """Never touch the real history while testing."""
    monkeypatch.setattr(history, "DB_PATH", tmp_path / "history.db")
