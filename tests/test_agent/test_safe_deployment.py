"""Safe deployment: the initializer must produce a Safe we actually own.

All offline. The `setup(...)` calldata is decoded and asserted field by field,
so a wrong owner or a threshold above 1 is caught here rather than after a
transaction has been paid for.

The paired runtime check is in `scripts/deploy_safe.py`, which reads owners and
threshold back FROM THE CHAIN after deployment and fails if they disagree --
intent is checked here, reality is checked there.
"""

from __future__ import annotations

import pytest

from agent.execution.chain import (
    SAFE_ABI,
    SAFE_FALLBACK_HANDLER,
    SAFE_L2_SINGLETON,
    SAFE_PROXY_FACTORY,
    SAFE_SETUP_ABI,
    ZERO_ADDRESS,
    encode_safe_setup,
)
from shared.config import BASE_SEPOLIA_CHAIN_ID

OWNER = "0x47B468df3177e980Ff98d517762B8AC5c9324B48"
OTHER = "0x" + "cd" * 20


@pytest.fixture
def w3():
    """An offline Web3 -- ABI encoding needs no RPC."""
    from web3 import Web3

    return Web3()


def decode_setup(w3, calldata: str):
    contract = w3.eth.contract(
        address=w3.to_checksum_address(SAFE_L2_SINGLETON), abi=SAFE_SETUP_ABI
    )
    _, args = contract.decode_function_input(calldata)
    return args


# ------------------------------------------------- the initializer ---------


def test_setup_names_exactly_our_owner(w3):
    args = decode_setup(w3, encode_safe_setup(w3, [OWNER], 1))
    assert args["_owners"] == [w3.to_checksum_address(OWNER)]
    assert len(args["_owners"]) == 1, "a second owner would be a second signer"


def test_setup_threshold_is_one(w3):
    """This architecture has exactly one signer; >1 could never be satisfied."""
    assert decode_setup(w3, encode_safe_setup(w3, [OWNER], 1))["_threshold"] == 1


def test_setup_performs_no_module_or_delegate_setup(w3):
    """`to`/`data` must be empty -- a delegatecall here could do anything."""
    args = decode_setup(w3, encode_safe_setup(w3, [OWNER], 1))
    assert args["to"] == w3.to_checksum_address(ZERO_ADDRESS)
    assert args["data"] == b""


def test_setup_pays_no_relayer(w3):
    """All payment fields zero: we fund our own gas, nobody is refunded."""
    args = decode_setup(w3, encode_safe_setup(w3, [OWNER], 1))
    assert args["paymentToken"] == w3.to_checksum_address(ZERO_ADDRESS)
    assert args["payment"] == 0
    assert args["paymentReceiver"] == w3.to_checksum_address(ZERO_ADDRESS)


def test_setup_uses_the_standard_fallback_handler(w3):
    args = decode_setup(w3, encode_safe_setup(w3, [OWNER], 1))
    assert args["fallbackHandler"] == w3.to_checksum_address(SAFE_FALLBACK_HANDLER)


def test_a_different_owner_produces_different_calldata(w3):
    """Guards against the owner being ignored and a constant emitted."""
    assert encode_safe_setup(w3, [OWNER], 1) != encode_safe_setup(w3, [OTHER], 1)


def test_the_initializer_is_deterministic(w3):
    """Same inputs, same calldata -- so the CREATE2 address is predictable."""
    assert encode_safe_setup(w3, [OWNER], 1) == encode_safe_setup(w3, [OWNER], 1)


# ---------------------------------------------- constants and guards -------


@pytest.mark.parametrize(
    "address",
    [SAFE_PROXY_FACTORY, SAFE_L2_SINGLETON, SAFE_FALLBACK_HANDLER],
)
def test_safe_contract_addresses_are_well_formed(w3, address):
    assert w3.is_checksum_address(address), f"{address} is not checksummed"


def test_the_three_safe_addresses_are_distinct():
    assert len({SAFE_PROXY_FACTORY, SAFE_L2_SINGLETON, SAFE_FALLBACK_HANDLER}) == 3


def test_base_sepolia_is_the_target_chain():
    assert BASE_SEPOLIA_CHAIN_ID == 84532


def test_the_safe_abi_can_read_owners_and_threshold():
    """`deploy_safe.py` and `SafeExecutor` both verify via these."""
    names = {f["name"] for f in SAFE_ABI}
    assert {"getOwners", "getThreshold", "nonce", "getTransactionHash", "execTransaction"} <= names


# ------------------------------------- the script's own safety wiring ------


def test_deploy_script_requires_an_explicit_mode():
    """Neither --dry-run nor --submit may be implied."""
    import re
    from pathlib import Path

    source = Path(__file__).resolve().parents[2] / "scripts" / "deploy_safe.py"
    text = source.read_text(encoding="utf-8")
    assert "add_mutually_exclusive_group(required=True)" in text
    assert "--dry-run" in text and "--submit" in text


def test_deploy_script_dry_run_never_submits():
    from pathlib import Path

    source = Path(__file__).resolve().parents[2] / "scripts" / "deploy_safe.py"
    text = source.read_text(encoding="utf-8")
    dry_branch = text.split("if args.dry_run:")[1].split("# -- submit")[0]
    assert "send_transaction" not in dry_branch
    assert "sign_hash" not in dry_branch
    # and the dry-run return must come before the only submission site
    assert text.index("if args.dry_run:") < text.index("wallet.send_transaction")


def test_deploy_script_verifies_owner_and_threshold_after_deploying():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / "scripts" / "deploy_safe.py").read_text(
        encoding="utf-8"
    )
    assert "deployed.owners == [owner]" in text
    assert "deployed.threshold == THRESHOLD" in text
    assert "chain_id == 84532" in text
    assert "load_safe(w3, predicted)" in text, "must read back from the chain"


def test_deploy_script_hardcodes_threshold_one():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / "scripts" / "deploy_safe.py").read_text(
        encoding="utf-8"
    )
    assert "THRESHOLD = 1" in text
