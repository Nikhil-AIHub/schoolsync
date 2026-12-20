"""Keeping school groups apart. This is the only place that decides which tenant a request is for.

The middleware runs before any route. For every path under /v1/tenants/{tenant}/:
- a missing or unknown X-Api-Key gets 401;
- a key for another tenant gets 404, the same answer as for something that doesn't exist, so it
  never confirms that another group's data exists.
Routes then read the tenant with the `current_tenant` dependency and pass it to every query.
"""
from __future__ import annotations

import hmac
import logging
import time
import uuid

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.errors import problem_response
from app.logging_setup import request_id_var, tenant_var

PREFIX = "/v1/tenants/"
log = logging.getLogger("schoolsync.request")


def _tenant_for_key(key: str, keys: dict[str, str]) -> str | None:
    for known, tenant in keys.items():
        if hmac.compare_digest(known.encode(), key.encode()):  # constant-time comparison
            return tenant
    return None


class TenantMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, api_keys: dict[str, str]) -> None:  # type: ignore[no-untyped-def]
        super().__init__(app)
        self.api_keys = api_keys

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        rid_token = request_id_var.set(rid)
        tenant_token = tenant_var.set(None)
        started = time.perf_counter()
        try:
            response = await self._authorise(request, call_next)
        finally:
            request_id_var.reset(rid_token)
        response.headers["X-Request-ID"] = rid
        log.info("request", extra={
            "request_id": rid, "tenant": tenant_var.get(), "method": request.method,
            "path": request.url.path, "status": response.status_code,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1)})
        tenant_var.reset(tenant_token)
        return response

    async def _authorise(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        if not path.startswith(PREFIX):
            return await call_next(request)
        path_tenant = path[len(PREFIX):].split("/", 1)[0]
        key = request.headers.get("x-api-key", "")
        caller = _tenant_for_key(key, self.api_keys) if key else None
        if caller is None:
            return problem_response(401, "unauthorized", "Missing or unknown API key",
                                    "Send your school group's API key in the X-Api-Key header.")
        if caller != path_tenant:
            return problem_response(404, "not_found", "Not found", "The requested resource was not found.")
        request.state.tenant = caller
        tenant_var.set(caller)
        return await call_next(request)


def current_tenant(request: Request) -> str:
    """FastAPI dependency: the tenant the middleware verified for this request."""
    return request.state.tenant  # type: ignore[no-any-return]
