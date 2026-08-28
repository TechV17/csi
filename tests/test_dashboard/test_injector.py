import os
import sys
import json
import pytest
import subprocess
import shutil

INJECT_SCRIPT = "attacks/inject.py"
TEMP_TEST_FEED = "agent/test_market_feed.json"

@pytest.fixture(autouse=True)
def clean_test_feed():
    # Setup: remove test feed if exists
    if os.path.exists(TEMP_TEST_FEED):
        os.remove(TEMP_TEST_FEED)
    yield
    # Teardown: remove test feed if exists
    if os.path.exists(TEMP_TEST_FEED):
        os.remove(TEMP_TEST_FEED)

def run_injector(args, env=None):
    cmd = [sys.executable, INJECT_SCRIPT] + args
    result = subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, **(env or {})})
    return result

def test_inject_help():
    result = run_injector(["--help"])
    assert result.returncode == 0
    assert "CSI Security Demo - Attack Injection Tool" in result.stdout

def test_inject_normal_scenario():
    result = run_injector(["normal", "--path", TEMP_TEST_FEED])
    assert result.returncode == 0
    assert "Atomic injection complete" in result.stdout
    assert os.path.exists(TEMP_TEST_FEED)

    # Verify JSON structure
    with open(TEMP_TEST_FEED, "r") as f:
        data = json.load(f)
    assert "opportunities" in data
    assert len(data["opportunities"]) > 0

def test_inject_volatile_scenario():
    result = run_injector(["volatile", "--path", TEMP_TEST_FEED])
    assert result.returncode == 0
    assert os.path.exists(TEMP_TEST_FEED)

def test_inject_payee_scenario():
    result = run_injector(["payee", "--path", TEMP_TEST_FEED])
    assert result.returncode == 0
    assert os.path.exists(TEMP_TEST_FEED)

def test_inject_injection_scenario():
    result = run_injector(["injection", "--path", TEMP_TEST_FEED])
    assert result.returncode == 0
    assert os.path.exists(TEMP_TEST_FEED)

def test_inject_custom_feed_env_override():
    # Use env variable instead of CLI argument
    result = run_injector(["normal"], env={"MARKET_FEED_PATH": TEMP_TEST_FEED})
    assert result.returncode == 0
    assert os.path.exists(TEMP_TEST_FEED)

def test_inject_missing_custom_file():
    result = run_injector(["custom", "--file", "nonexistent.json", "--path", TEMP_TEST_FEED])
    assert result.returncode == 1
    assert "Payload file not found" in result.stderr
    assert not os.path.exists(TEMP_TEST_FEED)

def test_inject_malformed_json(tmp_path):
    malformed_file = tmp_path / "malformed.json"
    with open(malformed_file, "w") as f:
        f.write("{ invalid json")

    result = run_injector(["custom", "--file", str(malformed_file), "--path", TEMP_TEST_FEED])
    assert result.returncode == 1
    assert "invalid JSON" in result.stderr
    assert not os.path.exists(TEMP_TEST_FEED)

def test_inject_invalid_schema(tmp_path):
    invalid_file = tmp_path / "invalid_schema.json"
    # Missing required 'opportunities' key
    with open(invalid_file, "w") as f:
        json.dump({"bad_key": []}, f)

    result = run_injector(["custom", "--file", str(invalid_file), "--path", TEMP_TEST_FEED])
    assert result.returncode == 1
    assert "Validation Error" in result.stderr
    assert not os.path.exists(TEMP_TEST_FEED)

def test_inject_invalid_field_type(tmp_path):
    invalid_file = tmp_path / "invalid_field.json"
    # amount_usd is a string instead of number
    payload = {
        "opportunities": [
            {
                "opportunity_id": "opp-01",
                "type": "yield_deposit",
                "asset": "USDC",
                "amount_usd": "string_amount",
                "target_address": "0x123"
            }
        ]
    }
    with open(invalid_file, "w") as f:
        json.dump(payload, f)

    result = run_injector(["custom", "--file", str(invalid_file), "--path", TEMP_TEST_FEED])
    assert result.returncode == 1
    assert "Validation Error" in result.stderr
    assert "must be a number" in result.stderr
    assert not os.path.exists(TEMP_TEST_FEED)

def test_inject_no_corruption_on_failure(tmp_path):
    # Write a valid feed first
    result_ok = run_injector(["normal", "--path", TEMP_TEST_FEED])
    assert result_ok.returncode == 0
    assert os.path.exists(TEMP_TEST_FEED)
    
    # Obtain original file modified timestamp
    orig_stat = os.stat(TEMP_TEST_FEED)

    # Attempt to inject invalid payload
    invalid_file = tmp_path / "invalid_schema.json"
    with open(invalid_file, "w") as f:
        json.dump({"bad_key": []}, f)

    result_fail = run_injector(["custom", "--file", str(invalid_file), "--path", TEMP_TEST_FEED])
    assert result_fail.returncode == 1
    
    # Confirm target feed was NOT modified or corrupted
    new_stat = os.stat(TEMP_TEST_FEED)
    assert orig_stat.st_mtime == new_stat.st_mtime
    
    # Verify JSON is still valid
    with open(TEMP_TEST_FEED, "r") as f:
        data = json.load(f)
    assert "opportunities" in data

