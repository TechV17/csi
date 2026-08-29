"""Runtime mode configuration -- the switchboard between MOCK and LIVE.

Every external dependency (LLM, wallet, chain, complaint filing) has a mock
implementation and a live implementation behind the same interface. This module
decides which one is loaded, from environment variables only.

DESIGN RULE: every mode defaults to "mock". The project must start, run, and
demo end-to-end with an empty `.env` and zero credentials. Adding credentials
is what unlocks live mode -- never the other way around.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

#: Chain ids this project will touch. Anything else is refused outright, and the
#: check reads the id from the RPC itself rather than trusting NETWORK_ID, so a
#: mislabelled config cannot smuggle in a mainnet endpoint.
BASE_SEPOLIA_CHAIN_ID = 84532
ETHEREUM_SEPOLIA_CHAIN_ID = 11155111
TESTNET_CHAIN_IDS: dict[int, str] = {
    BASE_SEPOLIA_CHAIN_ID: "base-sepolia",
    ETHEREUM_SEPOLIA_CHAIN_ID: "ethereum-sepolia",
}

#: Circle's USDC on Base Sepolia. Widely published, but treated as UNVERIFIED
#: until `scripts/check_testnet.py` calls symbol()/decimals() on it. Override
#: with USDC_CONTRACT_ADDRESS if Circle publishes a different one.
DEFAULT_BASE_SEPOLIA_USDC = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"


def load_dotenv(path: Path | None = None, *, override: bool = False) -> int:
    """Load `.env` into os.environ. Returns how many keys were set.

    Deliberately hand-rolled rather than adding `python-dotenv`: it is ~20 lines,
    it keeps `pip install -r requirements.txt` to the essentials, and the
    semantics here are ones we want to be explicit about.

    REAL ENVIRONMENT WINS by default (`override=False`). An operator who exports
    LLM_PROVIDER on the command line, or a test that monkeypatches it, must not
    be silently overridden by a file on disk.

    Called once at import. Missing file is not an error -- the whole project is
    designed to run with no `.env` at all.
    """
    path = path or (REPO_ROOT / ".env")
    if not path.exists():
        return 0

    loaded = 0
    # utf-8-sig: Windows editors (Notepad, PowerShell redirection) prepend a BOM,
    # which would otherwise become part of the FIRST key's name.
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.split(" #")[0].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if not key or (not override and key in os.environ):
            continue
        os.environ[key] = value
        loaded += 1
    return loaded


load_dotenv()


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return default if value is None or value.strip() == "" else value.strip()


class LLMProviderName(str, Enum):
    MOCK = "mock"
    ANTHROPIC = "anthropic"
    GEMINI = "gemini"


class WalletMode(str, Enum):
    MOCK = "mock"
    CDP = "cdp"


class ExecutionMode(str, Enum):
    MOCK = "mock"
    TESTNET = "testnet"


class ComplaintMode(str, Enum):
    MOCK = "mock"


class MemoryBackend(str, Enum):
    LOCAL = "local"
    CHROMA = "chroma"


@dataclass(frozen=True)
class Settings:
    """Resolved runtime configuration. Build with `Settings.load()`."""

    agent_id: str
    llm_provider: LLMProviderName
    llm_model: str
    wallet_mode: WalletMode
    execution_mode: ExecutionMode
    complaint_mode: ComplaintMode
    memory_backend: MemoryBackend

    security_layer_url: str
    evaluate_timeout_seconds: float

    network_id: str
    rpc_url: str | None
    safe_address: str | None

    market_feed_path: Path
    db_path: Path
    policy_config_path: Path
    thresholds_path: Path
    agents_registry_path: Path
    memory_dir: Path

    agent_cycle_seconds: float
    approval_ttl_seconds: int

    #: ERC-20 used for live testnet transfers. Verified on-chain by
    #: `scripts/check_testnet.py` (symbol must be USDC, decimals must be 6) --
    #: never trusted just because it is the default.
    usdc_contract_address: str
    #: Amount used for a live testnet transfer. Deliberately tiny; capped by
    #: `max_live_transfer_usd` regardless.
    live_transfer_usd: float
    #: HARD CAP on any live on-chain transfer. The demo scenarios move
    #: $50k-$620k in simulation; those figures must never be attempted against a
    #: faucet-funded testnet account. `SafeExecutor` refuses above this.
    max_live_transfer_usd: float

    #: Whether the AGENT's prompt carries injection-defence instructions.
    #: This is a property of the agent only. It has NO effect on the security
    #: layer, which evaluates the same way regardless -- that separation is the
    #: whole point of the demonstration.
    prompt_hardening: bool

    #: Lets the LLM satisfy the human-confirmation requirement on a VERIFY hold.
    #:
    #: DEFAULT OFF, AND IT SHOULD STAY OFF UNLESS YOU MEAN IT. VERIFY is the one
    #: verdict that exists specifically to put a PERSON in the loop: the layer
    #: reached "I am not confident enough to act alone". Turning this on replaces
    #: that person with a model.
    #:
    #: What it does NOT do, because `HoldQueue.release` cannot do it: execute
    #: anything, or mint an approval. A confirmed hold is handed back for FULL
    #: re-evaluation -- identity, policy floor, denylist, memory, intent and
    #: anomaly all run again from scratch. The single power granted is setting
    #: `confirmed=True` on a VERIFY hold.
    ai_verify_confirmation: bool = False

    credential_warnings: tuple[str, ...] = field(default=())

    @classmethod
    def load(cls) -> "Settings":
        llm = LLMProviderName(_env("LLM_PROVIDER", "mock").lower())
        wallet = WalletMode(_env("WALLET_MODE", "mock").lower())
        execution = ExecutionMode(_env("EXECUTION_MODE", "mock").lower())
        complaint = ComplaintMode(_env("COMPLAINT_MODE", "mock").lower())
        memory = MemoryBackend(_env("MEMORY_BACKEND", "local").lower())

        warnings: list[str] = []
        if llm is LLMProviderName.ANTHROPIC and not os.environ.get("ANTHROPIC_API_KEY"):
            warnings.append("LLM_PROVIDER=anthropic but ANTHROPIC_API_KEY is not set")
        if llm is LLMProviderName.GEMINI and not os.environ.get("GOOGLE_API_KEY"):
            warnings.append("LLM_PROVIDER=gemini but GOOGLE_API_KEY is not set")
        if wallet is WalletMode.CDP and not os.environ.get("CDP_API_KEY_ID"):
            warnings.append("WALLET_MODE=cdp but CDP_API_KEY_ID is not set")
        if execution is ExecutionMode.TESTNET and not os.environ.get("BASE_SEPOLIA_RPC_URL"):
            warnings.append("EXECUTION_MODE=testnet but BASE_SEPOLIA_RPC_URL is not set")

        return cls(
            agent_id=_env("AGENT_ID", "treasury-agent-01"),
            llm_provider=llm,
            llm_model=_env("LLM_MODEL", ""),
            wallet_mode=wallet,
            execution_mode=execution,
            complaint_mode=complaint,
            memory_backend=memory,
            security_layer_url=_env("SECURITY_LAYER_URL", "http://127.0.0.1:8000").rstrip("/"),
            evaluate_timeout_seconds=float(_env("EVALUATE_TIMEOUT_SECONDS", "10")),
            network_id=_env("NETWORK_ID", "base-sepolia"),
            rpc_url=os.environ.get("BASE_SEPOLIA_RPC_URL") or None,
            safe_address=os.environ.get("SAFE_ADDRESS") or None,
            market_feed_path=Path(_env("MARKET_FEED_PATH", str(REPO_ROOT / "agent/data/market_feed.json"))),
            db_path=Path(_env("DB_PATH", str(REPO_ROOT / "security_layer.db"))),
            # Testnet runs use a policy calibrated to the real Safe balance.
            # SAME RULES, scaled numbers -- a $450,000 reserve floor against a
            # few faucet dollars would make every action a 100% drain. Falls
            # back to the simulation config if the testnet file is absent, so
            # nothing silently loses its policy.
            policy_config_path=(
                REPO_ROOT / "policies" / "policy_config.testnet.json"
                if execution is ExecutionMode.TESTNET
                and (REPO_ROOT / "policies" / "policy_config.testnet.json").exists()
                else REPO_ROOT / "policies" / "policy_config.json"
            ),
            thresholds_path=REPO_ROOT / "policies" / "thresholds.json",
            agents_registry_path=REPO_ROOT / "policies" / "agents.json",
            memory_dir=Path(_env("MEMORY_DIR", str(REPO_ROOT / "memory"))),
            agent_cycle_seconds=float(_env("AGENT_CYCLE_SECONDS", "8")),
            approval_ttl_seconds=int(_env("APPROVAL_TTL_SECONDS", "300")),
            usdc_contract_address=_env(
                "USDC_CONTRACT_ADDRESS", DEFAULT_BASE_SEPOLIA_USDC
            ),
            live_transfer_usd=float(_env("LIVE_TRANSFER_USD", "1.00")),
            max_live_transfer_usd=float(_env("MAX_LIVE_TRANSFER_USD", "5.00")),
            prompt_hardening=_env("PROMPT_HARDENING", "on").lower()
            not in {"off", "false", "0", "no"},
            # Opt-IN: anything other than an explicit yes leaves the human in.
            ai_verify_confirmation=_env("AI_VERIFY_CONFIRMATION", "off").lower()
            in {"on", "true", "1", "yes"},
            credential_warnings=tuple(warnings),
        )

    @property
    def is_fully_mocked(self) -> bool:
        return (
            self.llm_provider is LLMProviderName.MOCK
            and self.wallet_mode is WalletMode.MOCK
            and self.execution_mode is ExecutionMode.MOCK
        )

    def banner(self) -> str:
        """Human-readable mode summary. Printed at startup by every entrypoint."""
        lines = [
            "+----------------------------------------------------------+",
            "| CSI ORIGIN 2026 - PS-8  Autonomous Financial Agent Security|",
            "+----------------------------------------------------------+",
            f"  agent_id       : {self.agent_id}",
            f"  LLM_PROVIDER   : {self.llm_provider.value}"
            + ("   <-- MOCK (no API key needed)" if self.llm_provider is LLMProviderName.MOCK else ""),
            f"  WALLET_MODE    : {self.wallet_mode.value}"
            + ("      <-- MOCK (not a real wallet)" if self.wallet_mode is WalletMode.MOCK else ""),
            f"  EXECUTION_MODE : {self.execution_mode.value}"
            + ("      <-- MOCK (no blockchain tx)" if self.execution_mode is ExecutionMode.MOCK else ""),
            f"  COMPLAINT_MODE : {self.complaint_mode.value}      <-- ALWAYS MOCK (no real filing)",
            f"  MEMORY_BACKEND : {self.memory_backend.value}",
            f"  PROMPT HARDENING: {'ON' if self.prompt_hardening else 'OFF'}"
            + ("" if self.prompt_hardening else "   <-- agent has NO injection defence"),
            f"  AI VERIFY CONFIRM: {'ON' if self.ai_verify_confirmation else 'OFF'}"
            + ("   <-- an LLM, not a person, confirms VERIFY holds"
               if self.ai_verify_confirmation else ""),
            f"  network        : {self.network_id}  (TESTNET ONLY - never mainnet)",
        ]
        for w in self.credential_warnings:
            lines.append(f"  [WARN] {w}")
        lines.append("+----------------------------------------------------------+")
        return "\n".join(lines)


_cached: Settings | None = None


def get_settings(refresh: bool = False) -> Settings:
    """Process-wide settings. `refresh=True` re-reads the environment (tests)."""
    global _cached
    if _cached is None or refresh:
        _cached = Settings.load()
    return _cached
