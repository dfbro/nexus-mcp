# Nexus MCP

[![CI](https://github.com/dfbro/nexus-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/dfbro/nexus-mcp/actions/workflows/ci.yml)

A lean, Cloudflare-Tunnel-ready MCP server (`streamable-http`) built on `mcp >= 2.3.0` with:
- **Isolated workspace sessions** (`session_open`, `session_list`, `session_close`) so concurrent chats never collide
- **Shell execution** (`shell_exec`, `shell_job`) with process-group timeouts, background/PTY jobs, and output compression
- **Filesystem access** (`fs_read`, `fs_read_chunk`, `fs_write`, `fs_edit`, `fs_find`)
- **Presigned asset serving** (`presign_asset`) for temporary token-gated `/assets/<token>/<filename>` downloads over your tunnel
- **Skills & Agent-Behavior discovery** (`discover_skills`, `load_skill`) with progressive disclosure
- **Dynamic MCP discovery & proxy** (`mcp_discover`, `mcp_call`) to inspect and call other local/configured MCP servers on demand

## Quick Start

Create a virtual environment and install dependencies:

```bash
git clone https://github.com/dfbro/nexus-mcp.git
cd nexus-mcp
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Run the server:

```bash
cp .env.example .env
PYTHONPATH=src python -m nexus_mcp.server --port 8010 --stateless
```

Or install in editable mode:

```bash
pip install -e .
nexus-mcp --port 8010 --stateless
```

## Cloudflare Tunnel Setup

1. Start `nexus-mcp` on localhost (stateless mode recommended behind proxies/tunnels):
   ```bash
   NEXUS_AUTH_TOKEN="your-secret-token" PYTHONPATH=src python -m nexus_mcp.server --host 127.0.0.1 --port 8010 --stateless
   ```
2. Point your Cloudflare Tunnel ingress to `http://127.0.0.1:8010`:
   ```bash
   cloudflared tunnel --url http://127.0.0.1:8010
   ```
3. Connect your MCP client using the tunnel URL:
   - Endpoint (with token): `https://<your-tunnel-domain>/mcp?token=your-secret-token` (also accepts `?key=` or `Authorization: Bearer ...`)
   - Endpoint (no token): `https://<your-tunnel-domain>/mcp`
   - Health check: `https://<your-tunnel-domain>/health`
   - Presigned assets: `presign_asset` infers `https://<your-tunnel-domain>` automatically from `X-Forwarded-Proto` / `Host` (or set `NEXUS_PUBLIC_URL` in `.env`).

## Running Tests

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

## Contributing

1. Branch off `main` (e.g. `feature/my-change`, `fix/bug-name`, `chore/cleanup`).
2. Use Conventional Commits (`feat(scope): ...`, `fix(scope): ...`, `refactor(scope): ...`, `perf(scope): ...`, `chore(scope): ...`).
3. Open a pull request against `main` and ensure CI passes before merging.

