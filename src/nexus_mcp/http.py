from __future__ import annotations

import hmac
from contextlib import asynccontextmanager
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from nexus_mcp import __version__
from nexus_mcp.context import AppContext
from nexus_mcp.slices import collect_slice_routes


class TokenAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Any, token: str) -> None:
        super().__init__(app)
        self.token = token

    async def dispatch(self, request: Request, call_next: Any) -> Any:
        if request.url.path == "/health" or request.url.path.startswith("/assets/"):
            return await call_next(request)

        provided = request.query_params.get("token") or request.query_params.get("key") or ""
        if not provided:
            auth_header = request.headers.get("authorization", "")
            if auth_header.lower().startswith("bearer "):
                provided = auth_header[7:].strip()

        if not hmac.compare_digest(provided, self.token):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return await call_next(request)


class PublicBaseUrlMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Any, state: dict[str, str], locked_url: str | None = None) -> None:
        super().__init__(app)
        self.state = state
        self.locked_url = locked_url

    async def dispatch(self, request: Request, call_next: Any) -> Any:
        if not self.locked_url and request.url.path == "/mcp":
            host = request.headers.get("x-forwarded-host") or request.headers.get("host")
            if host:
                proto = request.headers.get("x-forwarded-proto") or request.url.scheme or "http"
                proto = proto.split(",", 1)[0].strip()
                host = host.split(",", 1)[0].strip()
                self.state["base_url"] = f"{proto}://{host}"
        return await call_next(request)


def build_http_app(mcp: MCPServer, ctx: AppContext) -> Starlette:
    cfg = ctx.config
    security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    mcp_starlette = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=cfg.stateless_http,
        json_response=cfg.json_response,
        transport_security=security,
        host=cfg.host,
    )

    async def health(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "server": "nexus-mcp",
                "version": __version__,
                "transport": "streamable-http",
                "stateless_http": cfg.stateless_http,
                "auth_enabled": bool(cfg.auth_token),
            }
        )

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        async with mcp_starlette.router.lifespan_context(mcp_starlette):
            yield

    routes: list[Any] = [Route("/health", health, methods=["GET"])]
    routes.extend(collect_slice_routes(ctx))
    routes.append(Mount("/", app=mcp_starlette))

    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(PublicBaseUrlMiddleware, state=ctx.url_state, locked_url=cfg.public_url)
    if cfg.auth_token:
        app.add_middleware(TokenAuthMiddleware, token=cfg.auth_token)
    return app
