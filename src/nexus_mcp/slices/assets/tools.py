from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from nexus_mcp.context import AppContext


def register_tools(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name="presign_asset")
    async def tool_presign_asset(
        session_id: str,
        path: str,
        ttl_seconds: int = 300,
        one_shot: bool = False,
        filename: str | None = None,
    ) -> dict[str, Any]:
        """Register a file on this MCP server under a temporary signed URL (/assets/<token>/<filename>)."""
        sess, err = ctx.require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        try:
            target = ctx.sessions.resolve_path(sess, path)
        except PermissionError as exc:
            return {"error": str(exc)}
        return await ctx.assets.register(
            path=str(target),
            base_url=ctx.get_base_url(),
            ttl_seconds=ttl_seconds,
            one_shot=one_shot,
            filename=filename,
        )


def get_routes(ctx: AppContext) -> list[Route]:
    async def serve_asset(request: Request) -> Any:
        token = request.path_params["token"]
        filename = request.path_params["filename"]
        entry = ctx.assets.consume(token=token, filename=filename)
        if entry is None or not entry.path.is_file():
            return JSONResponse({"error": "Asset not found or expired"}, status_code=404)
        return FileResponse(
            entry.path,
            media_type=entry.mime_type,
            filename=entry.filename,
            content_disposition_type="inline",
            headers={"Cache-Control": "no-store"},
        )

    return [Route("/assets/{token}/{filename:path}", serve_asset, methods=["GET"])]
