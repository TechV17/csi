"""Live-execution safety rails, tested entirely OFFLINE.

Every test here runs with no credentials, no RPC and no chain. They assert the
refusals -- the paths that must never reach a network -- which is precisely the
part you cannot safely check by running it for real.

Covers, in order of the requested list:
  * mainnet chain id rejection
  * testnet never silently falls back to mock
  * MockWalletProvider cannot sign
  * unapproved / expired / consumed / tampered actions cannot execute
  * dry-run never submits
  * no fabricated transaction hashes anywhere
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from agent.execution.base import ExecutionError
from agent.execution.chain import ChainError, to_units
from agent.execution.factory import build_executor
from agent.execution.mock_executor import MOCK_REFERENCE_PREFIX, MockExecutor
from agent.wallet.base import SigningWallet, WalletProvider
from agent.wallet.mock_wallet import MockWalletProvider
from security.execution_gate import ExecutionGate
from shared.config import (
    BASE_SEPOLIA_CHAIN_ID,
    TESTNET_CHAIN_IDS,
    ExecutionMode,
    get_settings,
)
from shared.contracts.execution import ExecutionRefusalReason
from shared.contracts.proposed_action import utc_now
from shared.contracts.verdict import Verdict, VerdictType

MAINNET_IDS = [1, 8453, 137, 56, 42161]


# -------------------------------------------------- mainnet chain id ------


@pytest.mark.parametrize("chain_id", MAINNET_IDS)
def test_mainnet_chain_ids_are_not_in_the_allowlist(chain_id):
    assert chain_id not in TESTNET_CHAIN_IDS
    assert BASE_SEPOLIA_CHAIN_ID == 84532


@pytest.mark.parametrize("chain_id", MAINNET_IDS)
def test_connect_refuses_a_mainnet_chain_id(monkeypatch, chain_id):
    """The guard reads the chain id from the RPC, so a mislabelled config cannot pass."""
    import agent.execution.chain as chain

    class FakeEth:
        def __init__(self, cid): self.chain_id = cid

    class FakeW3:
        def __init__(self, *a, **k): self.eth = FakeEth(chain_id)
        def is_connected(self): return True
        @staticmethod
        def HTTPProvider(*a, **k): return object()

    monkeypatch.setattr(chain, "connect", chain.connect)
    import sys, types
    fake_module = types.ModuleType("web3")
    fake_module.Web3 = FakeW3
    monkeypatch.setitem(sys.modules, "web3", fake_module)

    with pytest.raises(ChainError, match="not a known testnet"):
        chain.connect("https://example.invalid")


@pytest.mark.parametrize("chain_id", list(TESTNET_CHAIN_IDS))
def test_connect_accepts_known_testnets(monkeypatch, chain_id):
    import sys, types
    import agent.execution.chain as chain

    class FakeEth:
        def __init__(self, cid): self.chain_id = cid

    class FakeW3:
        def __init__(self, *a, **k): self.eth = FakeEth(chain_id)
        def is_connected(self): return True
        @staticmethod
        def HTTPProvider(*a, **k): return object()

    fake_module = types.ModuleType("web3")
    fake_module.Web3 = FakeW3
    monkeypatch.setitem(sys.modules, "web3", fake_module)

    _, cid, network = chain.connect("https://example.invalid")
    assert cid == chain_id
    assert network == TESTNET_CHAIN_IDS[chain_id]


def test_cdp_wallet_refuses_a_mainnet_network_name():
    from agent.wallet.base import WalletError
    from agent.wallet.cdp_wallet import CDPWalletProvider

    with pytest.raises(WalletError, match="testnet-only"):
        CDPWalletProvider(network="base-mainnet")


# ------------------------------------------- no silent fallback to mock ---


def test_testnet_execution_never_silently_falls_back(monkeypatch):
    """The defect this replaced: a misconfigured live run reporting mock success."""
    monkeypatch.setenv("EXECUTION_MODE", "testnet")
    monkeypatch.delenv("BASE_SEPOLIA_RPC_URL", raising=False)
    monkeypatch.delenv("SAFE_ADDRESS", raising=False)
    settings = get_settings(refresh=True)
    assert settings.execution_mode is ExecutionMode.TESTNET

    with pytest.raises(ExecutionError):
        build_executor(MockWalletProvider(), settings)  # allow_fallback defaults to False


def test_the_security_layer_refuses_to_start_on_a_broken_testnet_config(monkeypatch):
    """Fails at startup rather than quietly simulating."""
    from security.api import SecurityLayer

    monkeypatch.setenv("EXECUTION_MODE", "testnet")
    monkeypatch.delenv("BASE_SEPOLIA_RPC_URL", raising=False)
    monkeypatch.delenv("SAFE_ADDRESS", raising=False)
    settings = get_settings(refresh=True)

    with pytest.raises(ExecutionError):
        SecurityLayer(settings=settings, db_path=":memory:")


def test_mock_mode_still_tolerates_a_half_configured_environment(monkeypatch):
    """Offline demo must keep working with nothing configured."""
    monkeypatch.setenv("EXECUTION_MODE", "mock")
    settings = get_settings(refresh=True)
    executor = build_executor(MockWalletProvider(), settings)
    assert executor.mock is True


# ------------------------------------------ MockWalletProvider cannot sign --


def test_mock_wallet_is_a_wallet_but_not_a_signer():
    wallet = MockWalletProvider()
    assert isinstance(wallet, WalletProvider)
    assert not isinstance(wallet, SigningWallet), "the mock must never be able to sign"


@pytest.mark.parametrize("method", ["sign_hash", "send_transaction", "address"])
def test_mock_wallet_exposes_no_signing_surface(method):
    assert not hasattr(MockWalletProvider(), method)


def test_safe_executor_refuses_a_wallet_that_cannot_sign(monkeypatch):
    """Even fully configured, a mock wallet cannot reach a chain."""
    from agent.execution.safe_executor import SafeExecutor

    monkeypatch.setenv("BASE_SEPOLIA_RPC_URL", "https://example.invalid")
    monkeypatch.setenv("SAFE_ADDRESS", "0x" + "ab" * 20)
    with pytest.raises(ExecutionError, match="cannot sign"):
        SafeExecutor(MockWalletProvider(), settings=get_settings(refresh=True))


def test_the_cdp_wallet_declares_the_signing_capability():
    """Structural check -- no credentials, no network."""
    from agent.wallet.cdp_wallet import CDPWalletProvider

    for method in ("sign_hash", "send_transaction", "address"):
        assert hasattr(CDPWalletProvider, method)
    assert CDPWalletProvider.mock is False


# ------------------------------------------- the gate still gates ----------


def approve(action, verdict_type=VerdictType.EXECUTE, **kw) -> Verdict:
    return Verdict(action_id=action.action_id, verdict=verdict_type, risk_score=0.1, **kw)


def test_unapproved_action_cannot_execute(make_action):
    _, refusal = ExecutionGate().redeem(make_action())
    assert refusal is ExecutionRefusalReason.NO_APPROVAL


def test_expired_approval_cannot_execute(make_action):
    gate, action = ExecutionGate(ttl_seconds=300), None
    action = make_action()
    record = gate.issue(action, approve(action))
    record.expires_at = utc_now() - timedelta(seconds=1)
    _, refusal = gate.redeem(action)
    assert refusal is ExecutionRefusalReason.EXPIRED


def test_consumed_approval_cannot_execute(make_action):
    gate, action = ExecutionGate(), None
    action = make_action()
    gate.issue(action, approve(action))
    assert gate.redeem(action)[1] is None
    assert gate.redeem(action)[1] is ExecutionRefusalReason.ALREADY_CONSUMED


def test_fingerprint_mismatch_cannot_execute(make_action):
    gate = ExecutionGate()
    action = make_action(amount_usd=1.0)
    gate.issue(action, approve(action))
    tampered = action.model_copy(update={"amount_usd": 5_000.0})
    assert gate.redeem(tampered)[1] is ExecutionRefusalReason.FINGERPRINT_MISMATCH


# ------------------------------------------------- amounts and caps --------


def test_usd_converts_to_token_units_without_a_price_oracle():
    assert to_units(1.00, 6) == 1_000_000
    assert to_units(0.50, 6) == 500_000
    assert to_units(1.234567, 6) == 1_234_567


def test_a_dust_amount_that_rounds_to_zero_is_refused():
    with pytest.raises(ChainError, match="rounds to zero"):
        to_units(0.0000001, 6)


def test_there_is_a_hard_cap_on_live_transfers():
    """The $50k-$620k scenario figures must never be attempted on testnet."""
    settings = get_settings(refresh=True)
    assert settings.max_live_transfer_usd <= 100
    assert settings.live_transfer_usd <= settings.max_live_transfer_usd
    for scenario_amount in (50_000.0, 75_000.0, 620_000.0):
        assert scenario_amount > settings.max_live_transfer_usd


# --------------------------------------------- no fabricated hashes --------


def test_mock_execution_returns_no_transaction_hash(make_action):
    result = MockExecutor(MockWalletProvider()).execute(make_action(), 1.0)
    assert result.tx_hash is None
    assert result.tx_id.startswith(MOCK_REFERENCE_PREFIX)
    assert not result.tx_id.startswith("0x"), "must not look like a chain hash"
    assert result.mock is True


def test_a_failed_mock_execution_also_has_no_hash(make_action):
    result = MockExecutor(MockWalletProvider()).execute(make_action(), 10_000_000.0)
    assert result.executed is False and result.tx_hash is None


def test_no_hash_shaped_literal_is_hardcoded_anywhere():
    """Guards against a placeholder hash ever being pasted into the source."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    pattern = re.compile(r"0x[0-9a-fA-F]{64}")
    offenders = []
    for path in list(root.glob("agent/**/*.py")) + list(root.glob("security/**/*.py")):
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line) and "test" not in path.name:
                offenders.append(f"{path.relative_to(root)}:{i}")
    assert not offenders, f"hash-shaped literals found: {offenders}"


def test_dry_run_is_an_explicit_constructor_flag():
    """Dry-run must be opt-in and visible, not an implicit default."""
    import inspect

    from agent.execution.safe_executor import SafeExecutor

    params = inspect.signature(SafeExecutor.__init__).parameters
    assert "dry_run" in params
    assert params["dry_run"].default is False, "dry_run must default to False"


def test_dry_run_path_returns_no_hash_and_does_not_execute():
    """The dry-run branch cannot report a transaction, by construction."""
    import inspect

    from agent.execution import safe_executor

    source = inspect.getsource(safe_executor.SafeExecutor._execute)
    dry_branch = source.split("if self.dry_run:")[1].split("# 3.")[0]
    assert "executed=False" in dry_branch
    assert "tx_hash=None" in dry_branch
    assert "send_transaction" not in dry_branch
    assert "sign_hash" not in dry_branch


def test_signing_happens_only_after_the_dry_run_check():
    """Ordering matters: a dry run must return before anything is signed."""
    import inspect

    from agent.execution import safe_executor

    source = inspect.getsource(safe_executor.SafeExecutor._execute)
    assert source.index("if self.dry_run:") < source.index("sign_hash")
