from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from nexus_mcp.context import AppContext
from nexus_mcp.slices.skills.service import discover_skills


def register_tools(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name="session_open")
    async def tool_session_open(
        directory: str,
        label: str | None = None,
        strict_root: bool = False,
        create_if_missing: bool = False,
    ) -> dict[str, Any]:
        """Select and lock a working directory for this chat, returning session_id and available skills/behaviors."""
        res = ctx.sessions.open_session(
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
                res["skills_hint"] = (
                    "Call load_skill(session_id, name_or_path) to load full instructions for any matching skill."
                )
        return res

    @mcp.tool(name="session_list")
    async def tool_session_list() -> dict[str, Any]:
        """List active workspace sessions so you can inspect or resume a session_id."""
        return ctx.sessions.list_sessions()

    @mcp.tool(name="session_close")
    async def tool_session_close(session_id: str) -> dict[str, Any]:
        """Close an active workspace session when finished."""
        return ctx.sessions.close_session(session_id=session_id)
