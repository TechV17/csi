"""`alert` contract (Part G). TEAM-OWNED.

`type` is kept as a free string so Member 2 can raise dependency-failure alerts
(e.g. `db_unavailable`, `risk_engine_unavailable`) in addition to the Part G
examples (circuit_breaker | repeat_attack | policy_config_error).
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class Alert(BaseModel):
    model_config = ConfigDict(extra="ignore")

    alert_id: str
    type: str
    detail: str
    timestamp: str
