---
name: cloudflare-tunnel-ops
description: Best practices for running and debugging Nexus MCP behind a Cloudflare Tunnel over Streamable HTTP.
tags: [cloudflare, tunnel, mcp, http]
---
# Cloudflare Tunnel Operations for Nexus MCP

1. **Stateless HTTP (`--stateless`)**: Use stateless mode when routing through Cloudflare Tunnel so edge reconnects never invalidate in-memory MCP sessions.
2. **DNS Rebinding Protection**: Disabled by default in `nexus-mcp` so `*.trycloudflare.com` and custom tunnel `Host` headers are accepted without `421 Misdirected Request`.
3. **Health Checks**: `GET /health` is unauthenticated and returns JSON status for `cloudflared` and uptime monitors.
4. **Bearer Auth**: Set `NEXUS_AUTH_TOKEN` to require `Authorization: Bearer <token>` on `/mcp`.
