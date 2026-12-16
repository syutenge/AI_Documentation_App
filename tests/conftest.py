"""Shared test fixtures: a fresh, temporary database for every test."""

import pytest

from subsystems.s5_records.database import close_db, init_db


@pytest.fixture
def db(tmp_path):
    """Create an empty database in a temporary folder and close it after the test."""
    engine = init_db(tmp_path / "test.db")
    yield engine
    close_db()
