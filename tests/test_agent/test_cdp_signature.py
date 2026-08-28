"""CDP signature -> Safe signature conversion. Offline, no credentials.

REGRESSION: `sign_hash` did `str(getattr(raw, "signature", raw))`. CDP returns
an `eth_account.datastructures.SignedMessage` whose `.signature` is `HexBytes`,
and `str()` on that yields the PYTHON BYTES REPR (`b'\\x11\\x11...'`), whose
length varies with the byte values. That is where "expected 132, got 172" came
from -- not a 172-character signature, but the repr of a valid 65-byte one.
"""

from __future__ import annotations

import pytest
from eth_account.datastructures import SignedMessage
from hexbytes import HexBytes

from agent.execution.base import ExecutionError
from agent.wallet.base import SigningWallet, WalletError, WalletProvider
from agent.wallet.cdp_wallet import cdp_signature_to_safe
from agent.wallet.mock_wallet import MockWalletProvider
from shared.contracts.execution import ExecutionRefusalReason
from security.execution_gate import ExecutionGate

R = b"\x11" * 32
S = b"\x22" * 32


def signed_message(v: int = 28, r: bytes = R, s: bytes = S) -> SignedMessage:
    """Exactly what `EvmServerAccount.unsafe_sign_hash()` returns."""
    raw = HexBytes(r + s + bytes([v]))
    return SignedMessage(
        message_hash=HexBytes(b"\xaa" * 32),
        r=int.from_bytes(r, "big"),
        s=int.from_bytes(s, "big"),
        v=v,
        signature=raw,
    )


# ------------------------------------- 1. valid CDP signature -> 65 bytes --


def test_a_valid_cdp_signature_becomes_exactly_65_bytes():
    out = cdp_signature_to_safe(signed_message())
    assert out.startswith("0x")
    assert len(out) == 132, "0x + 64 hex r + 64 hex s + 2 hex v"
    assert len(bytes.fromhex(out[2:])) == 65


def test_the_converted_signature_preserves_r_s_and_v():
    out = cdp_signature_to_safe(signed_message(v=27))
    raw = bytes.fromhex(out[2:])
    assert raw[0:32] == R
    assert raw[32:64] == S
    assert raw[64] == 27


def test_the_old_str_bug_is_reproduced_and_no_longer_used():
    """Proof the diagnosis was right, pinned so it cannot regress."""
    msg = signed_message()
    broken = str(msg.signature)
    assert broken.startswith("b'"), "str(HexBytes) is a bytes repr, not hex"
    assert len(broken) != 132
    assert len(cdp_signature_to_safe(msg)) == 132


# ---------------------------------------------- 2/3. malformed rejected ----


@pytest.mark.parametrize("bad", [None, 12345, object(), [], {}])
def test_uninterpretable_values_are_rejected(bad):
    with pytest.raises(WalletError):
        cdp_signature_to_safe(bad)


def test_non_hex_text_is_rejected():
    with pytest.raises(WalletError, match="not valid hex"):
        cdp_signature_to_safe("0xZZZZ")


@pytest.mark.parametrize("length", [0, 1, 32, 64, 66, 85, 128])
def test_wrong_length_signatures_are_rejected(length):
    with pytest.raises(WalletError, match="65-byte"):
        cdp_signature_to_safe(b"\x01" * length)


@pytest.mark.parametrize("v", [2, 26, 29, 31, 32, 255])
def test_an_unexpected_v_is_rejected_not_coerced(v):
    """A wrong v makes Safe recover a different address and revert."""
    with pytest.raises(WalletError, match="unexpected signature v"):
        cdp_signature_to_safe(R + S + bytes([v]))


@pytest.mark.parametrize("v_in, v_out", [(0, 27), (1, 28), (27, 27), (28, 28)])
def test_recovery_ids_are_normalised(v_in, v_out):
    assert int(cdp_signature_to_safe(signed_message(v=v_in))[-2:], 16) == v_out


# ------------------------------------------- 4. never silently truncated ---


def test_an_oversized_signature_is_refused_not_trimmed():
    oversized = R + S + bytes([28]) + b"\xff" * 20
    with pytest.raises(WalletError, match="NOT truncating"):
        cdp_signature_to_safe(oversized)


def test_conversion_prefers_structured_fields_over_the_raw_blob():
    """r/s/v cannot be fooled by a repr; the blob can.

    `SignedMessage` is an immutable NamedTuple, so this uses a stand-in with the
    same duck-type: usable r/s/v alongside an unusable `.signature`.
    """

    class Mixed:
        r = int.from_bytes(R, "big")
        s = int.from_bytes(S, "big")
        v = 28
        signature = "garbage-not-hex"

    out = cdp_signature_to_safe(Mixed())
    assert len(out) == 132
    assert bytes.fromhex(out[2:])[0:32] == R


def test_hex_string_and_bytes_inputs_agree():
    raw = R + S + bytes([28])
    assert cdp_signature_to_safe(raw) == cdp_signature_to_safe("0x" + raw.hex())


# ---------------------------------- 5/6/7. the surrounding guarantees ------


def test_5_mock_wallet_still_cannot_sign():
    wallet = MockWalletProvider()
    assert isinstance(wallet, WalletProvider)
    assert not isinstance(wallet, SigningWallet)
    assert not hasattr(wallet, "sign_hash")


def test_6_safe_executor_still_requires_a_signing_wallet(monkeypatch):
    from agent.execution.safe_executor import SafeExecutor
    from shared.config import get_settings

    monkeypatch.setenv("BASE_SEPOLIA_RPC_URL", "https://example.invalid")
    monkeypatch.setenv("SAFE_ADDRESS", "0x" + "ab" * 20)
    with pytest.raises(ExecutionError, match="cannot sign"):
        SafeExecutor(MockWalletProvider(), settings=get_settings(refresh=True))


def test_7_execution_still_requires_a_security_approval(make_action):
    """The signing fix must not have loosened the gate."""
    _, refusal = ExecutionGate().redeem(make_action())
    assert refusal is ExecutionRefusalReason.NO_APPROVAL


def test_the_cdp_wallet_uses_the_converter():
    """Guards against sign_hash drifting back to str()."""
    import inspect

    from agent.wallet import cdp_wallet

    source = inspect.getsource(cdp_wallet.CDPWalletProvider.sign_hash)
    assert "cdp_signature_to_safe" in source
    assert "str(signature)" not in source
