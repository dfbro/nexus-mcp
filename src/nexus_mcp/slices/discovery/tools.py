from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from nexus_mcp.context import AppContext
from nexus_mcp.slices.discovery.service import mcp_call, mcp_discover


def register_tools(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name="mcp_discover")
    async def tool_mcp_discover(
        session_id: str | None = None,
        config_paths: list[str] | None = None,
        probe_local_ports: bool = True,
        extra_urls: list[str] | None = None,
        timeout: float = 4.0,
    ) -> dict[str, Any]:
        """Discover other MCP servers from configs and live local HTTP ports, returning their tools."""
        ws_root = ctx.config.workspace_root
        if session_id:
            sess = ctx.sessions.get_session(session_id)
            if sess is not None:
                ws_root = Path(sess.root_dir)
        return await mcp_discover(
            config_paths=config_paths,
            probe_local_ports=probe_local_ports,
            extra_urls=extra_urls,
            timeout=timeout,
            self_port=ctx.config.port,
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
