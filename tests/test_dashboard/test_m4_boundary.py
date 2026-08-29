"""M4 is a VIEWER. Structural proof that it cannot move value.

The dashboard displays what the security layer decided. It must not be able to
approve, sign, execute, or reach a wallet -- and neither must the projection
layer that feeds it.

These assertions parse the AST rather than grepping text, so a docstring that
merely NAMES a forbidden symbol (as this one does) cannot trip them. A security
test that fails on its own explanation is worse than no test.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

FORBIDDEN_IMPORTS = {
    "SafeExecutor", "SigningWallet", "ExecutionGate", "CDPWallet",
    "build_executor", "build_wallet",
}
FORBIDDEN_CALLS = {"send_transaction", "sign_hash", "unsafe_sign_hash"}


def _offenders(paths) -> list[str]:
    found: list[str] = []
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name in FORBIDDEN_IMPORTS:
                        found.append(f"{path.name}:{node.lineno} imports {alias.name}")
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in FORBIDDEN_CALLS:
                    found.append(f"{path.name}:{node.lineno} calls .{node.func.attr}()")
    return found


def test_dashboard_projection_cannot_reach_execution_machinery():
    """`security/dashboard_view.py` reads rows. It holds no wallet, no gate."""
    assert _offenders([REPO_ROOT / "security" / "dashboard_view.py"]) == []


def test_the_boundary_test_actually_detects_a_violation(tmp_path):
    """Proves the AST check is not vacuously passing."""
    planted = tmp_path / "planted.py"
    planted.write_text(
        "from agent.execution.safe_executor import SafeExecutor\n"
        "def go(w):\n    return w.send_transaction({})\n",
        encoding="utf-8",
    )
    found = _offenders([planted])
    assert any("imports SafeExecutor" in f for f in found)
    assert any("calls .send_transaction()" in f for f in found)


def test_no_fabricating_backend_exists_anywhere():
    """The reference M4 project shipped `dev_backend.py`, which FABRICATED every
    verdict from hardcoded literals -- no identity, policy, memory, intent or
    anomaly evaluation of any kind.

    This rebuild has no mock backend at all. The dashboard's only data source is
    the real security layer, so a demo cannot accidentally be run against
    invented numbers.
    """
    assert not (REPO_ROOT / "dev_backend.py").exists()
    assert not (REPO_ROOT / "dashboard" / "mock_backend.py").exists()
    assert not (REPO_ROOT / "dashboard" / "react").exists()

    # Nothing anywhere may define a FastAPI app besides the real layer.
    apps: list[str] = []
    for path in REPO_ROOT.rglob("*.py"):
        if any(p in path.parts for p in ("__pycache__", ".venv", "node_modules")):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "FastAPI":
                    apps.append(path.relative_to(REPO_ROOT).as_posix())
    assert apps == ["security/api.py"], (
        f"exactly one FastAPI app is allowed, found: {apps}"
    )
    # The dashboard must not sit inside an importable package.
    assert not (REPO_ROOT / "dashboard" / "__init__.py").exists()


def test_dashboard_has_no_second_contract_definitions():
    """M4's `shared/contracts/schemas.py` redefined `RiskAssessment`.

    One production definition per canonical contract; the dashboard's view
    models live in `security/dashboard_view.py` under distinct names.
    """
    assert not (REPO_ROOT / "shared" / "contracts" / "schemas.py").exists()

    tree = ast.parse(
        (REPO_ROOT / "security" / "dashboard_view.py").read_text(encoding="utf-8")
    )
    classes = {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}
    canonical = {
        "ProposedAction", "Verdict", "RiskAssessment", "PolicyDecision",
        "AuthorityPolicy", "BehavioralAnomaly", "IntentAssessment",
        "MemoryMatch", "MemoryEntry",
    }
    assert classes & canonical == set(), (
        f"dashboard_view redefines canonical contracts: {classes & canonical}"
    )


def test_dashboard_endpoints_are_read_only_except_the_demo_controls(layer):
    """Nothing the dashboard calls can approve or execute.

    `/dev/trigger_scenario` runs the ordinary agent, which must still pass
    through evaluate + the execution gate -- it is not a bypass.
    """
    from security.api import create_app

    app = create_app(layer)
    dev_routes = {
        r.path: (r.methods - {"HEAD", "OPTIONS"})
        for r in app.routes
        if hasattr(r, "methods") and r.path.startswith("/dev")
    }
    assert set(dev_routes) == {
        "/dev/scenarios", "/dev/verdict_events", "/dev/agent_status",
        "/dev/trigger_scenario/{scenario_id}", "/dev/reset",
    }
    # None of them is an execution route.
    assert "/dev/execute" not in dev_routes


def test_trigger_scenario_agent_holds_no_executor_or_gate(layer):
    """The demo agent is the ordinary agent: proposer only."""
    agent = layer.demo_agent()
    attrs = set(vars(agent))
    assert not (attrs & {"executor", "_executor", "gate", "_gate", "signer"})
    # Its only route to the layer is a security client.
    assert type(agent.security).__name__ == "InProcessSecurityClient"
    assert not hasattr(agent.security, "_wallet")
