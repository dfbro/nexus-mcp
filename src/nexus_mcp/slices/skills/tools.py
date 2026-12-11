from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from nexus_mcp.context import AppContext
from nexus_mcp.slices.skills.service import discover_skills, load_skill


def register_tools(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name="discover_skills")
    async def tool_discover_skills(
        session_id: str,
        query: str | None = None,
        include_behaviors: bool = True,
        extra_dirs: list[str] | None = None,
    ) -> dict[str, Any]:
        """Discover skills (SKILL.md) and agent-behavior files in global & session dirs (call session_open first)."""
        sess, err = ctx.require_session(session_id)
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
        sess, err = ctx.require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        return load_skill(name_or_path=name_or_path, workspace_root=Path(sess.root_dir))
