import pytest
import os
import sqlite3
from fastapi.testclient import TestClient

@pytest.fixture(scope="module")
def test_client():
    from dev_backend import app
    client = TestClient(app)
    yield client

@pytest.fixture(autouse=True)
def clean_db():
    # Make sure we clean complaints table between test runs
    DB_PATH = "complaints.db"
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("CREATE TABLE IF NOT EXISTS complaints (complaint_id TEXT PRIMARY KEY, reference_id TEXT UNIQUE, schema_version TEXT, pattern_id TEXT, attacker_identifier TEXT, action_id TEXT, reasons TEXT, filed_at TEXT)")
    cursor.execute("DELETE FROM complaints")
    conn.commit()
    conn.close()
    yield

