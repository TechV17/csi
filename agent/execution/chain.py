"""Base Sepolia chain helpers: RPC, ERC-20 and Safe encoding.

Shared by the preflight check, the Safe deployment script and `SafeExecutor`,
so the testnet guard and the amount conversion exist in exactly one place.

WHY NO `safe-eth-py`
--------------------
The Safe transaction hash is obtained by CALLING `getTransactionHash(...)` on the
Safe contract itself, rather than reconstructing EIP-712 locally. That is both
simpler and safer: the hash we sign is by definition the hash the contract will
check, so there is no way for a local encoding bug to produce a signature over
the wrong thing. It also keeps the dependency list to `web3`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from shared.config import TESTNET_CHAIN_IDS

log = logging.getLogger(__name__)


class ChainError(RuntimeError):
    """Anything wrong with the chain connection or configuration."""


# Minimal ABIs -- only the functions actually used.
ERC20_ABI = [
    {"name": "transfer", "type": "function", "stateMutability": "nonpayable",
     "inputs": [{"name": "to", "type": "address"}, {"name": "amount", "type": "uint256"}],
     "outputs": [{"name": "", "type": "bool"}]},
    {"name": "balanceOf", "type": "function", "stateMutability": "view",
     "inputs": [{"name": "account", "type": "address"}],
     "outputs": [{"name": "", "type": "uint256"}]},
    {"name": "decimals", "type": "function", "stateMutability": "view",
     "inputs": [], "outputs": [{"name": "", "type": "uint8"}]},
    {"name": "symbol", "type": "function", "stateMutability": "view",
     "inputs": [], "outputs": [{"name": "", "type": "string"}]},
]

SAFE_ABI = [
    {"name": "nonce", "type": "function", "stateMutability": "view",
     "inputs": [], "outputs": [{"name": "", "type": "uint256"}]},
    {"name": "getThreshold", "type": "function", "stateMutability": "view",
     "inputs": [], "outputs": [{"name": "", "type": "uint256"}]},
    {"name": "getOwners", "type": "function", "stateMutability": "view",
     "inputs": [], "outputs": [{"name": "", "type": "address[]"}]},
    {"name": "VERSION", "type": "function", "stateMutability": "view",
     "inputs": [], "outputs": [{"name": "", "type": "string"}]},
    {"name": "getTransactionHash", "type": "function", "stateMutability": "view",
     "inputs": [
         {"name": "to", "type": "address"}, {"name": "value", "type": "uint256"},
         {"name": "data", "type": "bytes"}, {"name": "operation", "type": "uint8"},
         {"name": "safeTxGas", "type": "uint256"}, {"name": "baseGas", "type": "uint256"},
         {"name": "gasPrice", "type": "uint256"}, {"name": "gasToken", "type": "address"},
         {"name": "refundReceiver", "type": "address"}, {"name": "_nonce", "type": "uint256"},
     ],
     "outputs": [{"name": "", "type": "bytes32"}]},
    {"name": "execTransaction", "type": "function", "stateMutability": "payable",
     "inputs": [
         {"name": "to", "type": "address"}, {"name": "value", "type": "uint256"},
         {"name": "data", "type": "bytes"}, {"name": "operation", "type": "uint8"},
         {"name": "safeTxGas", "type": "uint256"}, {"name": "baseGas", "type": "uint256"},
         {"name": "gasPrice", "type": "uint256"}, {"name": "gasToken", "type": "address"},
         {"name": "refundReceiver", "type": "address"}, {"name": "signatures", "type": "bytes"},
     ],
     "outputs": [{"name": "", "type": "bool"}]},
]

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
OPERATION_CALL = 0


def connect(rpc_url: str):
    """Connect to the RPC and REFUSE anything that is not a known testnet.

    The chain id is read from the endpoint itself, so a config that merely
    claims to be testnet cannot get past this.
    """
    try:
        from web3 import Web3
    except ImportError as exc:
        raise ChainError("the `web3` package is not installed. Run: pip install web3") from exc

    w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 30}))
    if not w3.is_connected():
        raise ChainError(f"could not connect to the RPC endpoint at {rpc_url}")

    chain_id = w3.eth.chain_id
    if chain_id not in TESTNET_CHAIN_IDS:
        raise ChainError(
            f"REFUSING TO PROCEED: chain id {chain_id} is not a known testnet. "
            f"This project must never touch mainnet or real funds. "
            f"Allowed: {TESTNET_CHAIN_IDS}"
        )
    return w3, chain_id, TESTNET_CHAIN_IDS[chain_id]


@dataclass(frozen=True)
class TokenInfo:
    address: str
    symbol: str
    decimals: int


def load_token(w3, address: str) -> TokenInfo:
    """Read symbol/decimals from the contract. Never trust a configured address."""
    try:
        contract = w3.eth.contract(address=w3.to_checksum_address(address), abi=ERC20_ABI)
        return TokenInfo(
            address=w3.to_checksum_address(address),
            symbol=contract.functions.symbol().call(),
            decimals=int(contract.functions.decimals().call()),
        )
    except Exception as exc:  # noqa: BLE001
        raise ChainError(
            f"{address} does not behave like an ERC-20 on this chain: {exc}"
        ) from exc


def token_balance(w3, token: TokenInfo, holder: str) -> float:
    contract = w3.eth.contract(address=token.address, abi=ERC20_ABI)
    raw = contract.functions.balanceOf(w3.to_checksum_address(holder)).call()
    return raw / (10**token.decimals)


def to_units(amount_usd: float, decimals: int) -> int:
    """USD -> token base units. USDC is 1:1 with USD, so no price oracle."""
    units = int(round(float(amount_usd) * (10**decimals)))
    if units <= 0:
        raise ChainError(f"amount ${amount_usd} rounds to zero token units")
    return units


def encode_erc20_transfer(w3, token: TokenInfo, to: str, units: int) -> str:
    """Calldata for `transfer(address,uint256)`."""
    contract = w3.eth.contract(address=token.address, abi=ERC20_ABI)
    return contract.encode_abi("transfer", args=[w3.to_checksum_address(to), units])


def safe_contract(w3, safe_address: str):
    return w3.eth.contract(address=w3.to_checksum_address(safe_address), abi=SAFE_ABI)


@dataclass(frozen=True)
class SafeInfo:
    address: str
    owners: list[str]
    threshold: int
    nonce: int
    version: str


def load_safe(w3, safe_address: str) -> SafeInfo:
    try:
        safe = safe_contract(w3, safe_address)
        try:
            version = safe.functions.VERSION().call()
        except Exception:  # noqa: BLE001 - older deployments may not expose it
            version = "unknown"
        return SafeInfo(
            address=w3.to_checksum_address(safe_address),
            owners=[w3.to_checksum_address(o) for o in safe.functions.getOwners().call()],
            threshold=int(safe.functions.getThreshold().call()),
            nonce=int(safe.functions.nonce().call()),
            version=version,
        )
    except ChainError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ChainError(
            f"{safe_address} does not behave like a Safe on this chain: {exc}"
        ) from exc


@dataclass(frozen=True)
class SafeTransaction:
    """One Safe transaction, plus the hash its owners must sign."""

    to: str
    value: int
    data: str
    operation: int
    safe_tx_gas: int
    base_gas: int
    gas_price: int
    gas_token: str
    refund_receiver: str
    nonce: int
    safe_tx_hash: str

    def as_args(self) -> list:
        return [
            self.to, self.value, self.data, self.operation, self.safe_tx_gas,
            self.base_gas, self.gas_price, self.gas_token, self.refund_receiver,
        ]


def build_safe_transaction(w3, safe_address: str, to: str, data: str, value: int = 0) -> SafeTransaction:
    """Build a Safe tx and ask the CONTRACT for the hash to sign.

    Calling `getTransactionHash` on-chain rather than reconstructing EIP-712
    locally means the hash we sign is, by construction, the hash the contract
    will verify.
    """
    safe = safe_contract(w3, safe_address)
    nonce = int(safe.functions.nonce().call())
    to_cs = w3.to_checksum_address(to)
    data_bytes = bytes.fromhex(data[2:] if data.startswith("0x") else data)

    args = [to_cs, value, data_bytes, OPERATION_CALL, 0, 0, 0, ZERO_ADDRESS, ZERO_ADDRESS, nonce]
    safe_tx_hash = safe.functions.getTransactionHash(*args).call()

    return SafeTransaction(
        to=to_cs, value=value, data=data, operation=OPERATION_CALL,
        safe_tx_gas=0, base_gas=0, gas_price=0,
        gas_token=ZERO_ADDRESS, refund_receiver=ZERO_ADDRESS,
        nonce=nonce, safe_tx_hash="0x" + safe_tx_hash.hex().removeprefix("0x"),
    )


def encode_exec_transaction(w3, safe_address: str, tx: SafeTransaction, signatures: str) -> str:
    """Calldata for `execTransaction(...)` with the collected signatures."""
    safe = safe_contract(w3, safe_address)
    data_bytes = bytes.fromhex(tx.data[2:] if tx.data.startswith("0x") else tx.data)
    sig_bytes = bytes.fromhex(signatures[2:] if signatures.startswith("0x") else signatures)
    return safe.encode_abi(
        "execTransaction",
        args=[
            tx.to, tx.value, data_bytes, tx.operation, tx.safe_tx_gas,
            tx.base_gas, tx.gas_price, tx.gas_token, tx.refund_receiver, sig_bytes,
        ],
    )


# ---------------------------------------------------------------------------
# Safe v1.4.1 canonical deployments.
#
# VERIFIED on Base Sepolia (chain 84532) by reading `eth_getCode` at each
# address -- every one returns deployed bytecode. `scripts/deploy_safe.py`
# re-checks this at runtime rather than trusting the constants below.
#
# The L2 singleton is used rather than the mainnet one: on L2s Safe deploys
# SafeL2, which emits additional events so indexers and the Safe UI can see the
# account. Functionally identical for our purposes.
# ---------------------------------------------------------------------------
SAFE_PROXY_FACTORY = "0x4e1DCf7AD4e460CfD30791CCC4F9c8a4f820ec67"   # 3,054 bytes
SAFE_L2_SINGLETON = "0x29fcB43b46531BcA003ddC8FCB67FFE91900C762"    # 24,421 bytes
SAFE_FALLBACK_HANDLER = "0xfd0732Dc9E303f09fCEf3a7388Ad10A83459Ec99"  # 5,637 bytes

SAFE_PROXY_FACTORY_ABI = [
    {"name": "createProxyWithNonce", "type": "function", "stateMutability": "nonpayable",
     "inputs": [
         {"name": "_singleton", "type": "address"},
         {"name": "initializer", "type": "bytes"},
         {"name": "saltNonce", "type": "uint256"},
     ],
     "outputs": [{"name": "proxy", "type": "address"}]},
    {"name": "proxyCreationCode", "type": "function", "stateMutability": "pure",
     "inputs": [], "outputs": [{"name": "", "type": "bytes"}]},
]

SAFE_SETUP_ABI = [
    {"name": "setup", "type": "function", "stateMutability": "nonpayable",
     "inputs": [
         {"name": "_owners", "type": "address[]"},
         {"name": "_threshold", "type": "uint256"},
         {"name": "to", "type": "address"},
         {"name": "data", "type": "bytes"},
         {"name": "fallbackHandler", "type": "address"},
         {"name": "paymentToken", "type": "address"},
         {"name": "payment", "type": "uint256"},
         {"name": "paymentReceiver", "type": "address"},
     ],
     "outputs": []},
]


def encode_safe_setup(w3, owners: list[str], threshold: int) -> str:
    """Calldata for `Safe.setup(...)` -- the proxy's initializer.

    This is what makes the new Safe OURS: it writes the owner list and the
    threshold into the proxy's storage in the same transaction that creates it,
    so there is never a moment where the Safe exists un-owned.

    `to`/`data` are zero (no module setup) and all payment fields are zero (no
    refund to a relayer -- we pay our own gas).
    """
    singleton = w3.eth.contract(address=w3.to_checksum_address(SAFE_L2_SINGLETON),
                                abi=SAFE_SETUP_ABI)
    return singleton.encode_abi(
        "setup",
        args=[
            [w3.to_checksum_address(o) for o in owners],
            int(threshold),
            ZERO_ADDRESS,
            b"",
            w3.to_checksum_address(SAFE_FALLBACK_HANDLER),
            ZERO_ADDRESS,
            0,
            ZERO_ADDRESS,
        ],
    )


def proxy_factory(w3):
    return w3.eth.contract(
        address=w3.to_checksum_address(SAFE_PROXY_FACTORY), abi=SAFE_PROXY_FACTORY_ABI
    )


def explorer_url(tx_hash: str, network: str = "base-sepolia") -> str:
    base = {
        "base-sepolia": "https://sepolia.basescan.org/tx/",
        "ethereum-sepolia": "https://sepolia.etherscan.io/tx/",
    }.get(network)
    return f"{base}{tx_hash}" if base else tx_hash


def address_url(address: str, network: str = "base-sepolia") -> str:
    base = {
        "base-sepolia": "https://sepolia.basescan.org/address/",
        "ethereum-sepolia": "https://sepolia.etherscan.io/address/",
    }.get(network)
    return f"{base}{address}" if base else address
