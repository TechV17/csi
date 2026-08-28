import pytest
import sqlite3
import json

def test_create_complaint_success(test_client):
    payload = {
        "schema_version": "1.0",
        "pattern_id": "pattern-12345",
        "attacker_identifier": "0xBadActorAddress",
        "evidence": {
            "action_id": "action-abc-123",
            "reasons": ["High anomaly score", "Suspicious transaction volume"]
        }
    }
    
    response = test_client.post("/complaint", json=payload)
    assert response.status_code == 200
    data = response.json()
    
    assert "complaint_id" in data
    assert "reference_id" in data
    assert data["status"] == "filed_mock"
    assert data["reference_id"].startswith("MOCK-REF-")
    
    # Verify in SQLite database directly
    conn = sqlite3.connect("complaints.db")
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM complaints WHERE complaint_id = ?", (data["complaint_id"],))
    row = cursor.fetchone()
    conn.close()
    
    assert row is not None
    assert row[1] == data["reference_id"] # reference_id
    assert row[3] == "pattern-12345" # pattern_id
    assert row[4] == "0xBadActorAddress" # attacker_identifier
    assert row[5] == "action-abc-123" # action_id
    reasons = json.loads(row[6])
    assert "High anomaly score" in reasons

def test_create_complaint_invalid_payload(test_client):
    # Missing required evidence object
    payload = {
        "schema_version": "1.0",
        "pattern_id": "pattern-12345",
        "attacker_identifier": "0xBadActorAddress"
    }
    response = test_client.post("/complaint", json=payload)
    assert response.status_code == 422 # Validation Error

def test_list_complaints(test_client):
    # Insert multiple complaints
    payload_1 = {
        "schema_version": "1.0",
        "pattern_id": "pattern-01",
        "attacker_identifier": "0x1111",
        "evidence": {
            "action_id": "action-01",
            "reasons": ["Reason 1"]
        }
    }
    payload_2 = {
        "schema_version": "1.0",
        "pattern_id": "pattern-02",
        "attacker_identifier": "0x2222",
        "evidence": {
            "action_id": "action-02",
            "reasons": ["Reason 2"]
        }
    }
    
    res1 = test_client.post("/complaint", json=payload_1)
    res2 = test_client.post("/complaint", json=payload_2)
    assert res1.status_code == 200
    assert res2.status_code == 200
    
    # Fetch list
    list_response = test_client.get("/complaints")
    assert list_response.status_code == 200
    complaints = list_response.json()
    
    assert len(complaints) == 2
    # Ordered newest first (descending)
    assert complaints[0]["pattern_id"] == "pattern-02"
    assert complaints[1]["pattern_id"] == "pattern-01"

