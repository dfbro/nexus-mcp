# Nexus MCP

A lean, Cloudflare-Tunnel-ready MCP server (`streamable-http`) built on `mcp >= 2.3.0` with:
- **Shell execution** (`shell_exec`) with process-group timeouts & output bounding
- **Filesystem access** (`fs_read`, `fs_write`, `fs_edit`, `fs_find`)
- **Skills & Agent-Behavior discovery** (`discover_skills`, `load_skill`) with progressive disclosure
- **Dynamic MCP discovery & proxy** (`mcp_discover`, `mcp_call`) to inspect and call other local/configured MCP servers on demand

## Quick Start

Run with the existing `.venv` or create a dedicated venv with `uv`:

```bash
cd /home/user-df69ce/nexus-mcp
/home/user-df69ce/gemini-antigravity-bridge/.venv/bin/python -m pip --version 2>/dev/null || true
PYTHONPATH=src /home/user-df69ce/gemini-antigravity-bridge/.venv/bin/python -m nexus_mcp.server --port 8010 --stateless
```

Or install in editable mode into a venv:
```bash
uv venv && uv pip install --offline -e .
nexus-mcp --port 8010 --stateless
```

## Cloudflare Tunnel Setup

1. Start `nexus-mcp` on localhost (stateless mode recommended behind proxies/tunnels):
   ```bash
   NEXUS_AUTH_TOKEN="your-secret-token" PYTHONPATH=src /home/user-df69ce/gemini-antigravity-bridge/.venv/bin/python -m nexus_mcp.server --host 127.0.0.1 --port 8010 --stateless
   ```
2. Point your Cloudflare Tunnel ingress to `http://127.0.0.1:8010`:
   ```bash
   cloudflared tunnel --url http://127.0.0.1:8010
   ```
3. Connect Gemini (or any MCP client) using the URL:
   - Endpoint (with token): `https://<your-tunnel-domain>/mcp?token=your-secret-token` (also accepts `?key=` or `Authorization: Bearer ...`)
   - Endpoint (no token): `https://<your-tunnel-domain>/mcp`
   - Health check: `https://<your-tunnel-domain>/health`
