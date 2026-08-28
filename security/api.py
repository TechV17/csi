"""FastAPI app for Member 2 (Part H endpoints only — no extras).

  POST /evaluate       proposed_action -> verdict            (Member 1)
  POST /execute        release a VERIFY/DELAY hold -> wallet  (internal)
  GET  /verdicts       recent verdicts                        (Member 4)
  GET  /audit          audit events (?action_id= to filter)   (Member 4)
  GET  /agent/status   passthrough to Member 1's wallet       (Member 4)
  GET  /events         SSE live stream                        (Member 4)
  GET  /healthz        liveness + dependency modes            (ops)

Errors: consistent `{ "error": str, "code": str }` envelope, correct HTTP status,
never a stack trace. Malformed /evaluate body -> 422 + `malformed_action` audit
event + internal fail-closed BLOCK semantics.
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from shared.contracts import ProposedAction
from .clients import build_clients
from .config_store import ConfigStore
from .db import DB
from .events import EventBroker
from .service import SecurityService
from .settings import Settings
from .util import now_iso


class ReleaseRequest(BaseModel):
    """Body for POST /execute (release a VERIFY/DELAY hold)."""

    model_config = ConfigDict(extra="ignore")

    action_id: str = Field(min_length=1)
    confirmed: bool = False
    force: bool = False


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or Settings.load()

    config = ConfigStore(settings.policy_config_path, settings.thresholds_path, settings.agents_path)
    db = DB(settings.db_path)
    events = EventBroker()
    risk, memory, wallet, complaint = build_clients(settings)
    service = SecurityService(config=config, db=db, events=events, risk=risk, memory=memory, wallet=wallet, complaint=complaint)

    app = FastAPI(title="Member 2 — Security Layer", version="1.0")
    app.state.settings = settings
    app.state.config = config
    app.state.db = db
    app.state.events = events
    app.state.service = service

    # ---- CORS ---------------------------------------------------------------
    # Member 4's dashboard is a browser app on a different origin (file://,
    # localhost:3000, ...). Without this, every fetch AND the EventSource stream
    # is blocked by the browser. Part H sets "no authentication for MVP
    # (local/testnet, single-team demo)", so credentials are off and any origin is
    # allowed; override with SECURITY_CORS_ORIGINS="http://localhost:3000,..." .
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,  # must stay False while allow_origins can be "*"
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ---- error handlers ------------------------------------------------------
    @app.exception_handler(RequestValidationError)
    async def _on_validation_error(request: Request, exc: RequestValidationError):
        action_id = None
        try:
            body = await request.json()
            if isinstance(body, dict):
                action_id = body.get("action_id")
        except Exception:  # noqa: BLE001
            body = None
        details = _sanitize_errors(exc)

        # Only /evaluate carries a proposed_action; a bad body elsewhere is a plain
        # request error, not a fail-closed security event.
        if request.url.path == "/evaluate":
            try:
                db.insert_audit_event(
                    "malformed_action",
                    {"path": request.url.path, "errors": details, "received": _safe(body)},
                    action_id,
                )
                events.publish_nowait("alert", db.record_alert("malformed_action", f"422 on {request.url.path}"))
            except Exception:  # noqa: BLE001
                pass
            return JSONResponse(
                status_code=422,
                content={
                    "error": "proposed_action failed schema validation; treated as BLOCK (fail closed)",
                    "code": "malformed_action",
                    "details": details,
                },
            )

        return JSONResponse(
            status_code=422,
            content={"error": "request body failed schema validation", "code": "invalid_request", "details": details},
        )

    @app.exception_handler(Exception)
    async def _on_unhandled(request: Request, exc: Exception):  # pragma: no cover - defensive
        try:
            db.insert_audit_event("system", {"path": request.url.path, "error": type(exc).__name__}, None)
        except Exception:  # noqa: BLE001
            pass
        return JSONResponse(status_code=500, content={"error": "internal error", "code": "internal_error"})

    # ---- endpoints --------------------------------------------------------
    # NOTE: these are sync `def` on purpose. The whole evaluate pipeline is
    # blocking (SQLite + httpx calls to Members 1/3/4, incl. Member 3's LLM intent
    # judge). FastAPI runs sync endpoints in a threadpool; declaring them `async`
    # would block the event loop and stall Member 4's SSE dashboard for the
    # duration of every evaluation.
    @app.post("/evaluate")
    def evaluate(action: ProposedAction):
        verdict = service.evaluate(action)
        return verdict.model_dump(mode="json")

    @app.post("/execute")
    def execute(body: ReleaseRequest):
        result = service.release(
            action_id=body.action_id,
            confirmed=body.confirmed,
            force=body.force,
        )
        if not result.get("ok", False):
            status = {
                "unknown_action": 404,
                "no_active_hold": 409,
                "blocked": 409,
                "verification_required": 428,
                "delay_not_elapsed": 425,
            }.get(result.get("code", ""), 409)
            return JSONResponse(status_code=status, content={"error": result.get("error", "cannot release"), "code": result.get("code", "cannot_release"), **result})
        return result

    @app.get("/verdicts")
    def verdicts(limit: int = Query(100, ge=1, le=1000)):
        return {"verdicts": db.list_verdicts(limit=limit), "generated_at": now_iso()}

    @app.get("/audit")
    def audit(limit: int = Query(200, ge=1, le=2000), action_id: Optional[str] = None):
        return {"events": db.list_audit(limit=limit, action_id=action_id), "generated_at": now_iso()}

    @app.get("/agent/status")
    def agent_status():
        # blocking HTTP call out to Member 1 when WALLET_MODE=http
        return service.agent_status()

    @app.get("/events")
    async def sse_events(replay: int = Query(0, ge=0, le=200), limit: int = Query(0, ge=0, le=10000)):
        return StreamingResponse(
            events.event_stream(replay=replay, limit=limit),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
        )

    @app.get("/healthz")
    def healthz():
        policy_cfg, policy_err = config.policy()
        agents_index, agents_err = config.agents()
        return {
            "status": "ok",
            "policy_config_loaded": policy_cfg is not None,
            "policy_error": policy_err,
            "identity_registry_loaded": agents_index is not None,
            "identity_error": agents_err,
            "modes": {
                "risk": settings.risk_mode,
                "wallet": settings.wallet_mode,
                "complaint": settings.complaint_mode,
            },
            "time": now_iso(),
        }

    return app


def _sanitize_errors(exc: RequestValidationError):
    """`exc.errors()` can carry a raw exception in `ctx`; make it JSON-safe."""
    import json

    out = []
    for e in exc.errors()[:20]:
        item = {k: v for k, v in e.items() if k != "ctx"}
        if "ctx" in e:
            item["ctx"] = {k: str(v) for k, v in e["ctx"].items()}
        try:
            json.dumps(item)
        except TypeError:
            item = {"loc": [str(x) for x in e.get("loc", [])], "msg": str(e.get("msg", "")), "type": str(e.get("type", ""))}
        out.append(item)
    return out


def _safe(obj):
    try:
        import json

        json.dumps(obj)
        return obj
    except Exception:  # noqa: BLE001
        return str(obj)[:500]


# uvicorn entrypoint: `uvicorn security.api:app`
app = create_app()
