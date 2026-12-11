from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client

DEFAULT_MCP_CONFIG_PATHS = [
    "~/.config/claude/claude_desktop_config.json",
    "~/.claude.json",
    "~/.cursor/mcp.json",
    "~/.gemini/settings.json",
    "~/.config/nexus-mcp/mcps.json",
    "~/.codex/config.json",
]


@dataclass
class DiscoveredServer:
    name: str
    transport: str  # "http" | "stdio"
    source: str
    url: str | None = None
    headers: dict[str, str] | None = None
    command: str | None = None
    args: list[str] | None = None
    env: dict[str, str] | None = None


# In-memory registry of discovered servers for mcp_call lookup
_SERVER_REGISTRY: dict[str, DiscoveredServer] = {}


def _get_listening_local_ports(exclude_port: int | None = None) -> list[int]:
    ports: set[int] = set()
    try:
        out = subprocess.check_output(["ss", "-tln"], text=True, timeout=2)
        for line in out.splitlines():
            for match in re.finditer(r"(?:127\.0\.0\.1|0\.0\.0\.0|\[::\]|\[::1\]):(\d+)\s", line):
                port = int(match.group(1))
                if port != exclude_port and port not in (22, 53, 5355):
                    ports.add(port)
    except Exception:
        pass
    return sorted(ports)


def _load_config_servers(config_paths: list[Path]) -> list[DiscoveredServer]:
    found: list[DiscoveredServer] = []
    for cfg_path in config_paths:
        if not cfg_path.is_file():
            continue
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        servers = data.get("mcpServers") or data.get("servers") or {}
        if not isinstance(servers, dict):
            continue
        for name, spec in servers.items():
            if not isinstance(spec, dict):
                continue
            url = spec.get("url") or spec.get("serverUrl") or spec.get("httpUrl")
            if url:
                found.append(
                    DiscoveredServer(
                        name=name,
                        transport="http",
                        source=str(cfg_path),
                        url=str(url),
                        headers=spec.get("headers") if isinstance(spec.get("headers"), dict) else None,
                    )
                )
            elif spec.get("command"):
                found.append(
                    DiscoveredServer(
                        name=name,
                        transport="stdio",
                        source=str(cfg_path),
                        command=str(spec["command"]),
                        args=[str(a) for a in spec.get("args", [])],
                        env={str(k): str(v) for k, v in spec.get("env", {}).items()} if spec.get("env") else None,
                    )
                )
    return found


async def _introspect_http_mcp(
    url: str, headers: dict[str, str] | None = None, timeout: float = 4.0
) -> dict[str, Any]:
    async def _run(http_client: httpx2.AsyncClient | None) -> dict[str, Any]:
        async with streamable_http_client(
            url, http_client=http_client, terminate_on_close=False
        ) as streams:
            read_stream, write_stream = streams[0], streams[1]
            async with ClientSession(read_stream, write_stream) as session:
                init_res = await asyncio.wait_for(session.initialize(), timeout=timeout)
                tools_res = await asyncio.wait_for(session.list_tools(), timeout=timeout)
                result = {
                    "reachable": True,
                    "server_info": {
                        "name": init_res.server_info.name if init_res.server_info else None,
                        "version": init_res.server_info.version if init_res.server_info else None,
                    },
                    "tools": [
                        {
                            "name": t.name,
                            "description": (t.description or "").strip().splitlines()[0][:160]
                            if (t.description or "").strip()
                            else "",
                        }
                        for t in tools_res.tools
                    ],
                }
        return result

    try:
        if headers:
            async with httpx2.AsyncClient(headers=headers, timeout=timeout) as http_client:
                return await _run(http_client)
        return await _run(None)
    except Exception as exc:
        return {"reachable": False, "error": f"{type(exc).__name__}: {exc}"}


async def _introspect_stdio_mcp(server: DiscoveredServer, timeout: float = 5.0) -> dict[str, Any]:
    merged_env = dict(os.environ)
    if server.env:
        merged_env.update(server.env)
    params = StdioServerParameters(command=server.command or "", args=server.args or [], env=merged_env)
    try:
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                init_res = await asyncio.wait_for(session.initialize(), timeout=timeout)
                tools_res = await asyncio.wait_for(session.list_tools(), timeout=timeout)
                return {
                    "reachable": True,
                    "server_info": {
                        "name": init_res.server_info.name if init_res.server_info else None,
                        "version": init_res.server_info.version if init_res.server_info else None,
                    },
                    "tools": [
                        {
                            "name": t.name,
                            "description": (t.description or "").strip().splitlines()[0][:160]
                            if (t.description or "").strip()
                            else "",
                        }
                        for t in tools_res.tools
                    ],
                }
    except Exception as exc:
        return {"reachable": False, "error": f"{type(exc).__name__}: {exc}"}


async def mcp_discover(
    config_paths: list[str] | None = None,
    probe_local_ports: bool = True,
    extra_urls: list[str] | None = None,
    timeout: float = 4.0,
    self_port: int | None = None,
    workspace_root: Path | None = None,
) -> dict[str, Any]:
    paths = [Path(p).expanduser() for p in (config_paths or DEFAULT_MCP_CONFIG_PATHS)]
    if workspace_root:
        paths.extend([workspace_root / "mcp.json", workspace_root / ".mcp.json", workspace_root / "mcps.json"])

    candidates = _load_config_servers(paths)
    seen_urls = {c.url for c in candidates if c.url}

    for url in extra_urls or []:
        if url not in seen_urls:
            candidates.append(DiscoveredServer(name=url, transport="http", source="extra_urls", url=url))
            seen_urls.add(url)

    if probe_local_ports:
        for port in _get_listening_local_ports(exclude_port=self_port):
            candidate_url = f"http://127.0.0.1:{port}/mcp"
            if candidate_url not in seen_urls:
                candidates.append(
                    DiscoveredServer(
                        name=f"local-port-{port}",
                        transport="http",
                        source="port_probe",
                        url=candidate_url,
                    )
                )
                seen_urls.add(candidate_url)

    async def inspect_one(srv: DiscoveredServer) -> dict[str, Any] | None:
        if srv.transport == "http" and srv.url:
            info = await _introspect_http_mcp(srv.url, headers=srv.headers, timeout=timeout)
            if srv.source == "port_probe" and not info.get("reachable"):
                return None  # Skip non-MCP local ports silently
            resolved_name = (info.get("server_info") or {}).get("name") or srv.name
            _SERVER_REGISTRY[resolved_name] = srv
            _SERVER_REGISTRY[srv.name] = srv
            return {
                "name": resolved_name,
                "transport": "http",
                "url": srv.url,
                "source": srv.source,
                **info,
            }
        if srv.transport == "stdio" and srv.command:
            info = await _introspect_stdio_mcp(srv, timeout=timeout)
            _SERVER_REGISTRY[srv.name] = srv
            return {
                "name": srv.name,
                "transport": "stdio",
                "command": f"{srv.command} {' '.join(srv.args or [])}".strip(),
                "source": srv.source,
                **info,
            }
        return None

    results = await asyncio.gather(*(inspect_one(c) for c in candidates))
    servers_out = [r for r in results if r is not None]
    return {"count": len(servers_out), "servers": servers_out}


async def mcp_call(
    server: str,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    target = _SERVER_REGISTRY.get(server)
    if target is None:
        if server.startswith(("http://", "https://")):
            target = DiscoveredServer(name=server, transport="http", source="direct", url=server)
        else:
            return {
                "error": f"Unknown MCP server '{server}'. Run mcp_discover first or pass a direct http(s)://.../mcp URL."
            }

    args = arguments or {}
    try:
        if target.transport == "http" and target.url:
            if target.headers:
                async with httpx2.AsyncClient(headers=target.headers, timeout=timeout) as http_client:
                    async with streamable_http_client(
                        target.url, http_client=http_client, terminate_on_close=False
                    ) as streams:
                        async with ClientSession(streams[0], streams[1]) as session:
                            await asyncio.wait_for(session.initialize(), timeout=timeout)
                            res = await asyncio.wait_for(session.call_tool(tool_name, args), timeout=timeout)
            else:
                async with streamable_http_client(target.url, terminate_on_close=False) as streams:
                    async with ClientSession(streams[0], streams[1]) as session:
                        await asyncio.wait_for(session.initialize(), timeout=timeout)
                        res = await asyncio.wait_for(session.call_tool(tool_name, args), timeout=timeout)
        else:
            merged_env = dict(os.environ)
            if target.env:
                merged_env.update(target.env)
            params = StdioServerParameters(
                command=target.command or "", args=target.args or [], env=merged_env
            )
            async with stdio_client(params) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await asyncio.wait_for(session.initialize(), timeout=timeout)
                    res = await asyncio.wait_for(session.call_tool(tool_name, args), timeout=timeout)

        content_out = []
        for item in res.content:
            if hasattr(item, "text"):
                content_out.append({"type": "text", "text": item.text})
            else:
                content_out.append({"type": getattr(item, "type", "unknown"), "data": str(item)})
        return {"server": server, "tool": tool_name, "is_error": res.is_error, "content": content_out}
    except Exception as exc:
        return {"server": server, "tool": tool_name, "is_error": True, "error": f"{type(exc).__name__}: {exc}"}
