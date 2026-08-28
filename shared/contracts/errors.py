"""Consistent error envelope (Part H): every endpoint returns
`{ "error": "string", "code": "string" }` with an appropriate HTTP status.
No stack traces are ever returned to callers.
"""
from __future__ import annotations

from pydantic import BaseModel


class ErrorResponse(BaseModel):
    error: str
    code: str
