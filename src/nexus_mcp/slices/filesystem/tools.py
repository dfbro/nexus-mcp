from __future__ import annotations

from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from nexus_mcp.context import AppContext
from nexus_mcp.slices.filesystem.service import fs_edit, fs_find, fs_read, fs_read_chunk, fs_write


def register_tools(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name="fs_read")
    async def tool_fs_read(
        session_id: str,
        path: str = ".",
        start_line: int = 1,
        end_line: int = 200,
    ) -> Any:
        """Read a text file slice, image (as MCP ImageContent), or list a directory relative to the session."""
        sess, err = ctx.require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        try:
            target = ctx.sessions.resolve_path(sess, path)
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
        sess, err = ctx.require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        try:
            target = ctx.sessions.resolve_path(sess, path)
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
        sess, err = ctx.require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        try:
            target = ctx.sessions.resolve_path(sess, path)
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
        sess, err = ctx.require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        try:
            target = ctx.sessions.resolve_path(sess, path)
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
        sess, err = ctx.require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        try:
            target_root = ctx.sessions.resolve_path(sess, root)
        except PermissionError as exc:
            return {"error": str(exc)}
        return fs_find(root=str(target_root), pattern=pattern, content_query=content_query, max_results=max_results)
