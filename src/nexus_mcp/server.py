from __future__ import annotations

import argparse
import sys

import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette

from nexus_mcp import __version__
from nexus_mcp.config import NexusConfig
from nexus_mcp.context import AppContext
from nexus_mcp.http import build_http_app
from nexus_mcp.slices import register_slices
from nexus_mcp.slices.sessions.manager import SessionManager

SERVER_INSTRUCTIONS = (
    "Nexus MCP uses isolated workspace sessions so concurrent chats never collide. "
    "MANDATORY FIRST STEP: Before calling shell_exec, fs_*, presign_asset, or skill tools, you MUST call "
    "session_open(directory=...) to select your working directory and obtain a session_id "
    "(or call session_list() to resume an existing one). Pass that session_id on every call. "
    "STYLE & CODING: Prioritize loading and using `caveman` (terse output) and `ponytail` (minimal YAGNI diffs) "
    "via load_skill(session_id, ...) when available. "
    "To visually inspect remote images or fetch large binaries, call presign_asset(session_id, path, one_shot=True) "
    "and download the returned URL, or fall back to fs_read_chunk. "
    "GIT WORKFLOW: For any repo edit, branch off main using feature/, fix/, chore/, docs/, refactor/, or perf/ "
    "prefixes, commit with Conventional Commits (e.g. feat(scope): ...), open a PR, wait for CI, and merge."
)


def create_mcp_server(
    config: NexusConfig,
    session_mgr: SessionManager | None = None,
    ctx: AppContext | None = None,
) -> MCPServer:
    app_ctx = ctx or AppContext(config=config, sessions=session_mgr or SessionManager())
    mcp = MCPServer(
        name="nexus-mcp",
        title="Nexus MCP",
        version=__version__,
        instructions=SERVER_INSTRUCTIONS,
        log_level=config.log_level,  # type: ignore[arg-type]
    )
    register_slices(mcp, app_ctx)
    return mcp


def create_http_app(config: NexusConfig, session_mgr: SessionManager | None = None) -> Starlette:
    ctx = AppContext(config=config, sessions=session_mgr or SessionManager())
    mcp = create_mcp_server(config, ctx=ctx)
    return build_http_app(mcp, ctx)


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
