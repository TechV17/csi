import os
import uuid
import sqlite3
import random
from datetime import datetime
import json
from typing import List
from fastapi import APIRouter, HTTPException
from shared.contracts.schemas import ComplaintPayload, ComplaintResponse

router = APIRouter()
DB_PATH = "complaints.db"

def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS complaints (
            complaint_id TEXT PRIMARY KEY,
            reference_id TEXT UNIQUE NOT NULL,
            schema_version TEXT NOT NULL,
            pattern_id TEXT NOT NULL,
            attacker_identifier TEXT NOT NULL,
            action_id TEXT NOT NULL,
            reasons TEXT NOT NULL,
            filed_at TEXT NOT NULL
        )
    """)
    conn.commit()
    conn.close()

# Initialize SQLite database schema
init_db()

def generate_mock_reference() -> str:
    # Generates a random uppercase reference ID matching MOCK-REF-XXXXX
    num = random.randint(10000, 99999)
    return f"MOCK-REF-{num}"

@router.post("/complaint", response_model=ComplaintResponse)
async def create_complaint(payload: ComplaintPayload):
    conn = get_db_connection()
    try:
        complaint_id = str(uuid.uuid4())
        reference_id = generate_mock_reference()
        filed_at = datetime.utcnow().isoformat() + "Z"

        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO complaints 
            (complaint_id, reference_id, schema_version, pattern_id, attacker_identifier, action_id, reasons, filed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                complaint_id,
                reference_id,
                payload.schema_version,
                payload.pattern_id,
                payload.attacker_identifier,
                payload.evidence.action_id,
                json.dumps(payload.evidence.reasons),
                filed_at
            )
        )
        conn.commit()

        return {
            "complaint_id": complaint_id,
            "reference_id": reference_id,
            "status": "filed_mock",
            "filed_at": filed_at
        }
    except sqlite3.IntegrityError:
        # Retry once if random reference ID collided
        return await create_complaint(payload)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")
    finally:
        conn.close()

@router.get("/complaints")
async def list_complaints():
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM complaints ORDER BY filed_at DESC")
        rows = cursor.fetchall()

        complaints_list = []
        for row in rows:
            complaints_list.append({
                "complaint_id": row["complaint_id"],
                "reference_id": row["reference_id"],
                "schema_version": row["schema_version"],
                "pattern_id": row["pattern_id"],
                "attacker_identifier": row["attacker_identifier"],
                "evidence": {
                    "action_id": row["action_id"],
                    "reasons": json.loads(row["reasons"])
                },
                "filed_at": row["filed_at"]
            })
        return complaints_list
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database query error: {str(e)}")
    finally:
        conn.close()

