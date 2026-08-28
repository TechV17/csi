"""The agent's ONLY route to the security layer -- and therefore to execution.

Every failure mode in this file resolves the same way: raise, so the agent skips
the cycle. There is no branch that returns a permissive default, no timeout
fallback that assumes approval, no "the layer is down so proceed" path.

Part Y, made concrete:

    security layer unreachable   -> SecurityLayerUnavailable -> no execution
    /evaluate times out          -> SecurityLayerUnavailable -> no execution
    non-2xx response             -> SecurityLayerUnavailable -> no execution
    malformed verdict body       -> SecurityLayerUnavailable -> no execution
    unknown verdict string       -> SecurityLayerUnavailable -> no execution
    verdict for a different id   -> SecurityLayerUnavailable -> no execution

The last one matters more than it looks: without it, a layer that echoed a stale
approval for some other action would be obeyed.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol, runtime_checkable

import httpx
from pydantic import ValidationError

from shared.contracts.execution import ExecutionResult
from shared.contracts.proposed_action import ProposedAction
from shared.contracts.verdict import Verdict

log = logging.getLogger(__name__)


class SecurityLayerUnavailable(RuntimeError):
    """The security layer could not render a trustworthy verdict.

    THE AGENT MUST NOT EXECUTE when this is raised. Not "retry and execute",
    not "execute a smaller amount" -- do nothing and log.
    """


@runtime_checkable
class SecurityClient(Protocol):
    def evaluate(self, action: ProposedAction) -> Verdict: ...
    def execute(self, action: ProposedAction) -> ExecutionResult: ...


def _parse_verdict(body: Any, action: ProposedAction) -> Verdict:
    """Validate a verdict before it is allowed to influence anything."""
    try:
        verdict = Verdict.model_validate(body)
    except ValidationError as exc:
        raise SecurityLayerUnavailable(
            f"security layer returned a verdict that failed validation: {exc}"
        ) from exc
    if verdict.action_id != action.action_id:
        raise SecurityLayerUnavailable(
            f"verdict is for action {verdict.action_id!r}, but we asked about "
            f"{action.action_id!r}; refusing to act on a mismatched approval"
        )
    return verdict


class HttpSecurityClient:
    """Talks to the security layer over HTTP (the real deployment shape)."""

    def __init__(self, base_url: str, timeout: float = 10.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def evaluate(self, action: ProposedAction) -> Verdict:
        try:
            response = httpx.post(
                f"{self.base_url}/evaluate", json=action.to_wire(), timeout=self.timeout
            )
        except httpx.TimeoutException as exc:
            raise SecurityLayerUnavailable(f"/evaluate timed out after {self.timeout}s") from exc
        except httpx.HTTPError as exc:
            raise SecurityLayerUnavailable(f"could not reach the security layer: {exc}") from exc

        if response.status_code != 200:
            raise SecurityLayerUnavailable(
                f"/evaluate returned HTTP {response.status_code}: {response.text[:300]}"
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise SecurityLayerUnavailable("/evaluate returned a non-JSON body") from exc
        return _parse_verdict(body, action)

    def execute(self, action: ProposedAction) -> ExecutionResult:
        try:
            response = httpx.post(
                f"{self.base_url}/execute",
                json={"action": action.to_wire()},
                timeout=self.timeout,
            )
        except httpx.HTTPError as exc:
            raise SecurityLayerUnavailable(f"could not reach /execute: {exc}") from exc

        try:
            body = response.json()
        except ValueError as exc:
            raise SecurityLayerUnavailable("/execute returned a non-JSON body") from exc

        try:
            return ExecutionResult.model_validate(body)
        except ValidationError as exc:
            raise SecurityLayerUnavailable(f"/execute returned an unusable body: {exc}") from exc


class InProcessSecurityClient:
    """Calls the SecurityLayer object directly -- for tests and the demo runner.

    Deliberately routed through the SAME `evaluate` / `execute` methods the HTTP
    handlers use, so a test that passes here is testing the real pipeline rather
    than a convenient shortcut around it.
    """

    def __init__(self, layer) -> None:
        self._layer = layer

    def evaluate(self, action: ProposedAction) -> Verdict:
        try:
            verdict = self._layer.evaluate(action)
        except Exception as exc:  # noqa: BLE001 - an internal fault must still fail closed
            raise SecurityLayerUnavailable(f"security layer raised while evaluating: {exc}") from exc
        return _parse_verdict(verdict.to_wire(), action)

    def execute(self, action: ProposedAction) -> ExecutionResult:
        try:
            return self._layer.execute(action)
        except Exception as exc:  # noqa: BLE001
            raise SecurityLayerUnavailable(f"security layer raised while executing: {exc}") from exc
