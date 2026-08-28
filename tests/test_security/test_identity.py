from __future__ import annotations

import json

from security.config_store import ConfigStore
from security.identity import authorize
from shared.contracts import ProposedAction

from .conftest import make_action


def _action(**kw) -> ProposedAction:
    return ProposedAction.model_validate(make_action(**kw))


def test_known_agent_authorized(components):
    idx, err = components["config"].agents()
    res = authorize(_action(), idx, err)
    assert res.authorized is True


def test_unknown_agent_rejected_fail_closed(components):
    idx, err = components["config"].agents()
    res = authorize(_action(agent_id="rogue-agent-99"), idx, err)
    assert res.authorized is False
    assert "unknown agent" in " ".join(res.reasons)


def test_action_type_not_authorized_for_agent(tmp_path):
    apath = tmp_path / "agents.json"
    apath.write_text(
        json.dumps({"agents": [{"agent_id": "treasury-agent-01", "authorized_action_types": ["allocate"]}]}),
        encoding="utf-8",
    )
    ppath = tmp_path / "policy_config.json"
    ppath.write_text(json.dumps({"policy_id": "p", "max_transaction_usd": 1, "daily_limit_usd": 1}), encoding="utf-8")
    tpath = tmp_path / "thresholds.json"
    tpath.write_text("{}", encoding="utf-8")
    cfg = ConfigStore(str(ppath), str(tpath), str(apath))
    idx, err = cfg.agents()
    res = authorize(_action(action_type="transfer"), idx, err)
    assert res.authorized is False
    assert "not authorized for action_type" in " ".join(res.reasons)


def test_identity_registry_unavailable_fail_closed():
    res = authorize(_action(), None, "agents registry load failed")
    assert res.authorized is False
    assert "fail closed" in " ".join(res.reasons)
