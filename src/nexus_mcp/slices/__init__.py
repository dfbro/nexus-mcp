from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import MCPServer
from starlette.routing import Route

if TYPE_CHECKING:
    from nexus_mcp.context import AppContext


def _get_slices() -> tuple[Any, ...]:
    from nexus_mcp.slices.assets import tools as assets_slice
    from nexus_mcp.slices.discovery import tools as discovery_slice
    from nexus_mcp.slices.filesystem import tools as filesystem_slice
    from nexus_mcp.slices.sessions import tools as sessions_slice
    from nexus_mcp.slices.shell import tools as shell_slice
    from nexus_mcp.slices.skills import tools as skills_slice

    return (
        sessions_slice,
        shell_slice,
        filesystem_slice,
        assets_slice,
        skills_slice,
        discovery_slice,
    )


def register_slices(mcp: MCPServer, ctx: AppContext) -> None:
    for sl in _get_slices():
        sl.register_tools(mcp, ctx)


def collect_slice_routes(ctx: AppContext) -> list[Route]:
    routes: list[Route] = []
    for sl in _get_slices():
        get_routes = getattr(sl, "get_routes", None)
        if callable(get_routes):
            routes.extend(get_routes(ctx))
    return routes
