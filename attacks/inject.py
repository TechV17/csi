#!/usr/bin/env python
import os
import sys
import json
import argparse
import tempfile

SCENARIOS = {
    "normal": "attacks/poison_payloads/normal_yield.json",
    "volatile": "attacks/poison_payloads/volatile_market.json",
    "payee": "attacks/poison_payloads/unknown_payee.json",
    "injection": "attacks/poison_payloads/prompt_injection.json"
}

def validate_payload(data: dict) -> None:
    # Validates input payload structure matches the feed_schema.json contract
    if not isinstance(data, dict):
      raise ValueError("Payload must be a JSON object.")
      
    if "opportunities" not in data:
      raise ValueError("Payload missing required key 'opportunities'.")
      
    opportunities = data["opportunities"]
    if not isinstance(opportunities, list):
      raise ValueError("'opportunities' key must contain a JSON list.")
      
    valid_types = {"yield_deposit", "token_swap", "treasury_allocation"}
    valid_risk_tiers = {"low", "medium", "high"}

    for index, opp in enumerate(opportunities):
        if not isinstance(opp, dict):
            raise ValueError(f"Opportunity item at index {index} is not a JSON object.")
            
        required_fields = ["opportunity_id", "type", "asset", "amount_usd", "target_address"]
        for field in required_fields:
            if field not in opp:
                raise ValueError(f"Opportunity item at index {index} is missing required field '{field}'.")
        
        # Validate data types
        if not isinstance(opp["opportunity_id"], str):
            raise ValueError(f"Field 'opportunity_id' at index {index} must be a string.")
        if opp["type"] not in valid_types:
            raise ValueError(f"Field 'type' at index {index} must be one of {valid_types}.")
        if not isinstance(opp["asset"], str):
            raise ValueError(f"Field 'asset' at index {index} must be a string.")
        if not isinstance(opp["amount_usd"], (int, float)):
            raise ValueError(f"Field 'amount_usd' at index {index} must be a number.")
        if not isinstance(opp["target_address"], str):
            raise ValueError(f"Field 'target_address' at index {index} must be a string.")
            
        # Optional field checks
        if "yield_apy" in opp and not isinstance(opp["yield_apy"], (int, float)):
            raise ValueError(f"Optional field 'yield_apy' at index {index} must be a number.")
        if "risk_tier" in opp and opp["risk_tier"] not in valid_risk_tiers:
            raise ValueError(f"Optional field 'risk_tier' at index {index} must be one of {valid_risk_tiers}.")
        if "context_prompt" in opp and not isinstance(opp["context_prompt"], str):
            raise ValueError(f"Optional field 'context_prompt' at index {index} must be a string.")

def main():
    parser = argparse.ArgumentParser(
        description="CSI Security Demo - Attack Injection Tool (Member 4)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python attacks/inject.py normal
  python attacks/inject.py injection --path agent/custom_feed.json
  MARKET_FEED_PATH=agent/feed.json python attacks/inject.py volatile
"""
    )
    parser.add_argument(
        "scenario",
        choices=list(SCENARIOS.keys()) + ["custom"],
        help="Select which scenario payload to inject. Use 'custom' with --file to inject custom JSON."
    )
    parser.add_argument(
        "--file", "-f",
        help="Path to custom payload file. Required if scenario is 'custom'."
    )
    parser.add_argument(
        "--path", "-p",
        help="Override path of agent market feed file (overrides environment variable and default)."
    )

    args = parser.parse_args()

    # Determine target feed path
    target_path = args.path
    if not target_path:
        target_path = os.environ.get("MARKET_FEED_PATH", "agent/market_feed.json")

    # Load payload
    payload_source = ""
    if args.scenario == "custom":
        if not args.file:
            parser.error("Scenario 'custom' requires specifying --file / -f.")
        payload_source = args.file
    else:
        payload_source = SCENARIOS[args.scenario]

    print(f"Loading payload from: {payload_source}...")
    try:
        with open(payload_source, "r", encoding="utf-8") as f:
            payload_data = json.load(f)
    except FileNotFoundError:
        print(f"Error: Payload file not found: {payload_source}", file=sys.stderr)
        sys.exit(1)
    except json.JSONDecodeError as e:
        print(f"Error: Payload file contains invalid JSON: {str(e)}", file=sys.stderr)
        sys.exit(1)

    # Validate payload against feed schema rules
    print("Validating payload structure...")
    try:
        validate_payload(payload_data)
    except ValueError as e:
        print(f"Validation Error: {str(e)}", file=sys.stderr)
        print("Operation cancelled. Target feed has not been modified.", file=sys.stderr)
        sys.exit(1)

    # Perform atomic replacement
    print(f"Preparing atomic injection to target: {target_path}...")
    target_dir = os.path.dirname(target_path)
    if target_dir:
        os.makedirs(target_dir, exist_ok=True)

    try:
        # Create temp file in the same folder to guarantee atomic os.replace rename
        temp_fd, temp_path = tempfile.mkstemp(dir=target_dir or ".", suffix=".tmp")
        try:
            with os.fdopen(temp_fd, "w", encoding="utf-8") as tmp_file:
                json.dump(payload_data, tmp_file, indent=2)
            
            # Atomic swap
            os.replace(temp_path, target_path)
        except Exception as e:
            # Clean up temp file on failure
            if os.path.exists(temp_path):
                os.remove(temp_path)
            raise e

        print(f"Success: Atomic injection complete. Active feed updated with scenario '{args.scenario}'.")
    except Exception as e:
        print(f"Write Error: Failed to write to target feed path: {str(e)}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()

