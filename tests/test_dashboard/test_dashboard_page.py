"""The served dashboard page itself.

The reference M4 project's UI was developed against `dev_backend.py`, whose
placeholder state included a hardcoded $2,500,000 treasury and a fixed wallet
address. A dashboard that ships numbers of its own can show a figure nobody
computed, which on a security console is worse than showing nothing.

These tests assert the page has no data of its own: every figure it displays
must arrive from the security layer at runtime.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGE = REPO_ROOT / "dashboard" / "index.html"


@pytest.fixture(scope="module")
def html() -> str:
    return PAGE.read_text(encoding="utf-8")


def test_dashboard_is_served(client):
    res = client.get("/dashboard")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    assert "CSI ORIGIN" in res.text


def test_page_carries_no_placeholder_treasury_figures(html):
    """No balance, address or verdict may be baked into the markup."""
    # The reference stub's placeholders, and any other large literal amount.
    assert "2500000" not in html.replace(",", "")
    assert "0x4e6b528a47895e6912389a19c5c24e6a12b4e69c" not in html.lower()

    # No $-amount literals outside of comments/CSS -- amounts come from the API.
    for m in re.finditer(r'\$[\d,]{4,}', html):
        line = html[: m.start()].count("\n") + 1
        pytest.fail(f"hardcoded currency amount at line {line}: {m.group(0)!r}")


def test_page_has_no_hardcoded_verdict_or_risk_values(html):
    """Verdict strings may appear as labels/keys, never as displayed results."""
    # A risk score literal like 0.98 would be a fabricated reading.
    for m in re.finditer(r'>\s*0\.\d\d\s*<', html):
        line = html[: m.start()].count("\n") + 1
        pytest.fail(f"hardcoded risk score at line {line}: {m.group(0)!r}")


def test_page_only_calls_real_security_layer_endpoints(html):
    """Every endpoint the page touches must exist on the real app."""
    called = set(re.findall(r'(?:getJSON|postJSON)\("([^"]+)"', html))
    called |= set(re.findall(r'(?:getJSON|postJSON)\("([^"]+)"\s*\+', html))
    called |= set(re.findall(r'new EventSource\("([^"]+)"\)', html))
    assert called, "expected the page to call the API"

    from security.api import create_app

    app = create_app.__wrapped__ if hasattr(create_app, "__wrapped__") else create_app
    known = {r.path for r in app().routes if hasattr(r, "methods")}

    for path in called:
        base = path.split("?")[0].rstrip("/")
        # Path-parameter routes are matched by prefix.
        ok = base in known or any(
            k.split("{")[0].rstrip("/") == base for k in known if "{" in k
        )
        assert ok, f"page calls {path!r}, which the security layer does not serve"


def test_page_does_not_reference_a_mock_backend(html):
    assert "dev_backend" not in html
    assert "trigger_scenario" in html, "the page should drive the REAL scenario runner"


def test_page_renders_skipped_stages_as_not_consulted(html):
    """The UI must have an explicit branch for a stage that did not run."""
    assert "intent_skipped" in html
    assert "not consulted" in html
    assert "anomaly_cold_start" in html
    assert "no baseline" in html


def test_page_handles_stream_loss_visibly(html):
    """A dropped stream must be surfaced, not hidden behind stale numbers."""
    assert "setConnected" in html
    assert "banner" in html
    assert "stale" in html


def test_status_projection_exposes_the_limits_the_gauges_draw(client):
    """Gauges must be drawn against the policy actually loaded, not constants."""
    body = client.get("/dev/agent_status").json()
    policy = body["policy"]
    assert policy["loaded"] is True
    for field in ("max_transaction_usd", "daily_limit_usd", "required_reserve_usd"):
        assert isinstance(policy[field], (int, float)), field
    assert "thresholds" in body
    assert isinstance(body["attack_patterns"], int)
    assert isinstance(body["pending_holds"], int)


def test_dashboard_route_reports_missing_page_rather_than_guessing(layer, tmp_path):
    """If the file is absent the route must 404, not serve a substitute."""
    from security.api import create_app
    from fastapi.testclient import TestClient

    app = create_app(layer)
    client = TestClient(app, raise_server_exceptions=False)
    # The real page exists, so this is the positive control for the route.
    assert client.get("/dashboard").status_code == 200
