from __future__ import annotations

import argparse
import hmac
import sys
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route

from nexus_mcp import __version__
from nexus_mcp.config import NexusConfig
from nexus_mcp.sessions import SessionManager, WorkspaceSession
from nexus_mcp.tools.assets import AssetRegistry
from nexus_mcp.tools.discovery import mcp_call, mcp_discover
from nexus_mcp.tools.filesystem import fs_edit, fs_find, fs_read, fs_read_chunk, fs_write
from nexus_mcp.tools.shell import shell_exec, shell_job
from nexus_mcp.tools.skills import discover_skills, load_skill

SERVER_INSTRUCTIONS = (
    "Nexus MCP uses isolated workspace sessions so concurrent chats never collide. "
    "MANDATORY FIRST STEP: Before calling shell_exec, fs_*, or skill tools, you MUST call "
    "session_open(directory=...) to select your working directory and obtain a session_id "
    "(or call session_list() to resume an existing one). Pass that session_id on every call."
)


def _missing_session_error(session_id: str) -> dict[str, Any]:
    return {
        "error": (
            f"Invalid or missing session_id '{session_id}'. "
            "You MUST call session_open(directory=...) first to select and lock a working directory."
        )
    }


def create_mcp_server(
    config: NexusConfig,
    session_mgr: SessionManager | None = None,
    asset_registry: AssetRegistry | None = None,
    base_url_getter: Callable[[], str] | None = None,
) -> MCPServer:
    sessions = session_mgr or SessionManager()
    assets = asset_registry or AssetRegistry()
    get_base_url = base_url_getter or (
        lambda: config.public_url or f"http://{config.host}:{config.port}"
    )

    mcp = MCPServer(
        name="nexus-mcp",
        title="Nexus MCP",
        version=__version__,
        instructions=SERVER_INSTRUCTIONS,
        log_level=config.log_level,  # type: ignore[arg-type]
    )

    def _require_session(session_id: str) -> tuple[WorkspaceSession | None, dict[str, Any] | None]:
        sess = sessions.get_session(session_id)
        if sess is None:
            return None, _missing_session_error(session_id)
        return sess, None

    @mcp.tool(name="session_open")
    async def tool_session_open(
        directory: str,
        label: str | None = None,
        strict_root: bool = False,
        create_if_missing: bool = False,
    ) -> dict[str, Any]:
        """Select and lock a working directory for this chat, returning session_id and available skills/behaviors."""
        res = sessions.open_session(
            directory=directory,
            label=label,
            strict_root=strict_root,
            create_if_missing=create_if_missing,
        )
        if "error" not in res:
            found = discover_skills(include_behaviors=True, workspace_root=Path(res["root_dir"]))
            res["available_skills"] = [
                {
                    "name": it["name"],
                    "kind": it["kind"],
                    "description": str(it.get("description", ""))[:180],
                }
                for it in found.get("items", [])
            ]
            if res["available_skills"]:
                res["skills_hint"] = "Call load_skill(session_id, name_or_path) to load full instructions for any matching skill."
        return res

    @mcp.tool(name="session_list")
    async def tool_session_list() -> dict[str, Any]:
        """List active workspace sessions so you can inspect or resume a session_id."""
        return sessions.list_sessions()

    @mcp.tool(name="session_close")
    async def tool_session_close(session_id: str) -> dict[str, Any]:
        """Close an active workspace session when finished."""
        return sessions.close_session(session_id=session_id)

    @mcp.tool(name="shell_exec")
    async def tool_shell_exec(
        session_id: str,
        command: str,
        cwd: str | None = None,
        timeout: int = 30,
        env: dict[str, str] | None = None,
        raw: bool = False,
        background: bool = False,
        pty: bool = False,
    ) -> dict[str, Any]:
        """Run shell command in session dir; auto-backgrounds on timeout or background=True (pty=True for interactive CLIs)."""
        sess, err = _require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        try:
            target_cwd = sessions.resolve_path(sess, cwd) if cwd else Path(sess.cwd)
        except PermissionError as exc:
            return {"error": str(exc)}
        merged_env = dict(sess.env)
        merged_env["NEXUS_SESSION_ID"] = sess.session_id
        merged_env["NEXUS_WORKSPACE_ROOT"] = sess.root_dir
        if env:
            merged_env.update(env)
        return await shell_exec(
            command=command,
            cwd=str(target_cwd),
            timeout=timeout,
            env=merged_env,
            max_output_bytes=config.max_output_bytes,
            raw=raw,
            background=background,
            use_pty=pty,
            session_id=sess.session_id,
        )

    @mcp.tool(name="shell_job")
    async def tool_shell_job(
        session_id: str,
        action: Literal["poll", "send", "kill", "list"],
        job_id: str | None = None,
        input_text: str | None = None,
        offset: int = 0,
        err_offset: int = 0,
        raw: bool = False,
    ) -> dict[str, Any]:
        """Poll live stdout, send stdin, kill, or list background/auto-promoted shell jobs."""
        sess, err = _require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        return await shell_job(
            session_id=sess.session_id,
            action=action,
            job_id=job_id,
            input_text=input_text,
            offset=offset,
            err_offset=err_offset,
            max_output_bytes=config.max_output_bytes,
            raw=raw,
        )

    @mcp.tool(name="fs_read")
    async def tool_fs_read(
        session_id: str,
        path: str = ".",
        start_line: int = 1,
        end_line: int = 200,
    ) -> Any:
        """Read a text file slice, image (as MCP ImageContent), or list a directory relative to the session."""
        sess, err = _require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        try:
            target = sessions.resolve_path(sess, path)
        except PermissionError as exc:
            return {"error": str(exc)}
        return fs_read(path=str(target), start_line=start_line, end_line=end_line)

    @mcp.tool(name="fs_read_chunk")
    async def tool_fs_read_chunk(
        session_id: str,
        path: str,
        offset: int = 0,
        chunk_size: int = 3_145_728,
    ) -> dict[str, Any]:
        """Pull large binary/image files (>5MB) in base64 chunks with SHA-256 for exact reconstruction."""
        sess, err = _require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        try:
            target = sessions.resolve_path(sess, path)
        except PermissionError as exc:
            return {"error": str(exc)}
        return fs_read_chunk(path=str(target), offset=offset, chunk_size=chunk_size)

    @mcp.tool(name="fs_write")
    async def tool_fs_write(
        session_id: str,
        path: str,
        content: str,
        mode: Literal["overwrite", "append"] = "overwrite",
    ) -> dict[str, Any]:
        """Write or append text to a file relative to the session (call session_open first)."""
        sess, err = _require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        try:
            target = sessions.resolve_path(sess, path)
        except PermissionError as exc:
            return {"error": str(exc)}
        return fs_write(path=str(target), content=content, mode=mode)

    @mcp.tool(name="fs_edit")
    async def tool_fs_edit(
        session_id: str,
        path: str,
        old_text: str,
        new_text: str,
        replace_all: bool = False,
    ) -> dict[str, Any]:
        """Surgical search-and-replace in a file relative to the session (call session_open first)."""
        sess, err = _require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        try:
            target = sessions.resolve_path(sess, path)
        except PermissionError as exc:
            return {"error": str(exc)}
        return fs_edit(path=str(target), old_text=old_text, new_text=new_text, replace_all=replace_all)

    @mcp.tool(name="fs_find")
    async def tool_fs_find(
        session_id: str,
        root: str = ".",
        pattern: str = "*",
        content_query: str | None = None,
        max_results: int = 50,
    ) -> dict[str, Any]:
        """Find files by glob and optional text query inside the session (call session_open first)."""
        sess, err = _require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        try:
            target_root = sessions.resolve_path(sess, root)
        except PermissionError as exc:
            return {"error": str(exc)}
        return fs_find(root=str(target_root), pattern=pattern, content_query=content_query, max_results=max_results)

    @mcp.tool(name="presign_asset")
    async def tool_presign_asset(
        session_id: str,
        path: str,
        ttl_seconds: int = 300,
        one_shot: bool = False,
        filename: str | None = None,
    ) -> dict[str, Any]:
        """Register a file on this MCP server under a temporary signed URL (/assets/<token>/<filename>)."""
        sess, err = _require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        try:
            target = sessions.resolve_path(sess, path)
        except PermissionError as exc:
            return {"error": str(exc)}
        return await assets.register(
            path=str(target),
            base_url=get_base_url(),
            ttl_seconds=ttl_seconds,
            one_shot=one_shot,
            filename=filename,
        )

    @mcp.tool(name="discover_skills")
    async def tool_discover_skills(
        session_id: str,
        query: str | None = None,
        include_behaviors: bool = True,
        extra_dirs: list[str] | None = None,
    ) -> dict[str, Any]:
        """Discover skills (SKILL.md) and agent-behavior files in global & session dirs (call session_open first)."""
        sess, err = _require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        return discover_skills(
            query=query,
            include_behaviors=include_behaviors,
            extra_dirs=extra_dirs,
            workspace_root=Path(sess.root_dir),
        )

    @mcp.tool(name="load_skill")
    async def tool_load_skill(session_id: str, name_or_path: str) -> dict[str, Any]:
        """Load full instructions and bundled resources for a skill or behavior (call session_open first)."""
        sess, err = _require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        return load_skill(name_or_path=name_or_path, workspace_root=Path(sess.root_dir))

    @mcp.tool(name="mcp_discover")
    async def tool_mcp_discover(
        session_id: str | None = None,
        config_paths: list[str] | None = None,
        probe_local_ports: bool = True,
        extra_urls: list[str] | None = None,
        timeout: float = 4.0,
    ) -> dict[str, Any]:
        """Discover other MCP servers from configs and live local HTTP ports, returning their tools."""
        ws_root = config.workspace_root
        if session_id:
            sess = sessions.get_session(session_id)
            if sess is not None:
                ws_root = Path(sess.root_dir)
        return await mcp_discover(
            config_paths=config_paths,
            probe_local_ports=probe_local_ports,
            extra_urls=extra_urls,
            timeout=timeout,
            self_port=config.port,
            workspace_root=ws_root,
        )

    @mcp.tool(name="mcp_call")
    async def tool_mcp_call(
        server: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Invoke a tool on a discovered external MCP server (by name or http(s) URL)."""
        return await mcp_call(server=server, tool_name=tool_name, arguments=arguments, timeout=timeout)

    return mcp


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


def create_http_app(config: NexusConfig, session_mgr: SessionManager | None = None) -> Starlette:
    assets = AssetRegistry()
    url_state = {"base_url": config.public_url or f"http://{config.host}:{config.port}"}
    mcp = create_mcp_server(
        config,
        session_mgr=session_mgr,
        asset_registry=assets,
        base_url_getter=lambda: url_state["base_url"],
    )
    security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    mcp_starlette = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=config.stateless_http,
        json_response=config.json_response,
        transport_security=security,
        host=config.host,
    )

    async def health(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "server": "nexus-mcp",
                "version": __version__,
                "transport": "streamable-http",
                "stateless_http": config.stateless_http,
                "auth_enabled": bool(config.auth_token),
            }
        )

    async def serve_asset(request: Request) -> Any:
        token = request.path_params["token"]
        filename = request.path_params["filename"]
        entry = assets.consume(token=token, filename=filename)
        if entry is None or not entry.path.is_file():
            return JSONResponse({"error": "Asset not found or expired"}, status_code=404)
        return FileResponse(
            entry.path,
            media_type=entry.mime_type,
            filename=entry.filename,
            content_disposition_type="inline",
            headers={"Cache-Control": "no-store"},
        )

    @asynccontextmanager
    async def lifespan(app: Starlette):
        async with mcp_starlette.router.lifespan_context(mcp_starlette):
            yield

    app = Starlette(
        routes=[
            Route("/health", health, methods=["GET"]),
            Route("/assets/{token}/{filename:path}", serve_asset, methods=["GET"]),
            Mount("/", app=mcp_starlette),
        ],
        lifespan=lifespan,
    )

    app.add_middleware(PublicBaseUrlMiddleware, state=url_state, locked_url=config.public_url)
    if config.auth_token:
        app.add_middleware(TokenAuthMiddleware, token=config.auth_token)

    return app


def parse_args(argv: list[str] | None = None) -> NexusConfig:
    cfg = NexusConfig()
    parser = argparse.ArgumentParser(description="Nexus MCP Streamable HTTP Server")
    parser.add_argument("--host", default=cfg.host)
    parser.add_argument("--port", type=int, default=cfg.port)
    parser.add_argument("--token", default=cfg.auth_token, help="Auth token for /mcp (?token=... or Bearer)")
    parser.add_argument("--stateless", action="store_true", default=cfg.stateless_http)
    parser.add_argument("--stateful", action="store_true", help="Use stateful MCP sessions")
    parser.add_argument("--json-response", action="store_true", default=cfg.json_response)
    parser.add_argument("--workspace", default=str(cfg.workspace_root))
    parser.add_argument("--stdio", action="store_true", help="Run over stdio instead of HTTP")
    args = parser.parse_args(argv)

    cfg.host = args.host
    cfg.port = args.port
    cfg.auth_token = args.token
    cfg.stateless_http = False if args.stateful else args.stateless
    cfg.json_response = args.json_response
    cfg.workspace_root = cfg.workspace_root.__class__(args.workspace).expanduser().resolve()
    cfg._stdio = args.stdio  # type: ignore[attr-defined]
    return cfg


def main(argv: list[str] | None = None) -> None:
    cfg = parse_args(argv)
    if getattr(cfg, "_stdio", False):
        create_mcp_server(cfg).run(transport="stdio")
        return

    app = create_http_app(cfg)
    uvicorn.run(
        app,
        host=cfg.host,
        port=cfg.port,
        log_level=cfg.log_level.lower(),
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    main(sys.argv[1:])
