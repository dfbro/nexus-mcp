from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from nexus_mcp.context import AppContext
from nexus_mcp.slices.shell.service import shell_exec, shell_job


def register_tools(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name="shell_exec")
    async def tool_shell_exec(
        session_id: str,
        command: str,
        cwd: str | None = None,
        timeout: int = 30,
        env: dict[str, str] | None = None,
        raw: bool = False,
        background: bool = False,
        pty: bool = False,
    ) -> dict[str, Any]:
        """Run shell command in session dir; auto-backgrounds on timeout or background=True (pty=True for interactive CLIs)."""
        sess, err = ctx.require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        try:
            target_cwd = ctx.sessions.resolve_path(sess, cwd) if cwd else Path(sess.cwd)
        except PermissionError as exc:
            return {"error": str(exc)}
        merged_env = dict(sess.env)
        merged_env["NEXUS_SESSION_ID"] = sess.session_id
        merged_env["NEXUS_WORKSPACE_ROOT"] = sess.root_dir
        if env:
            merged_env.update(env)
        return await shell_exec(
            command=command,
            cwd=str(target_cwd),
            timeout=timeout,
            env=merged_env,
            max_output_bytes=ctx.config.max_output_bytes,
            raw=raw,
            background=background,
            use_pty=pty,
            session_id=sess.session_id,
        )

    @mcp.tool(name="shell_job")
    async def tool_shell_job(
        session_id: str,
        action: Literal["poll", "send", "kill", "list"],
        job_id: str | None = None,
        input_text: str | None = None,
        offset: int = 0,
        err_offset: int = 0,
        raw: bool = False,
    ) -> dict[str, Any]:
        """Poll live stdout, send stdin, kill, or list background/auto-promoted shell jobs."""
        sess, err = ctx.require_session(session_id)
        if err or sess is None:
            return err  # type: ignore[return-value]
        return await shell_job(
            session_id=sess.session_id,
            action=action,
            job_id=job_id,
            input_text=input_text,
            offset=offset,
            err_offset=err_offset,
            max_output_bytes=ctx.config.max_output_bytes,
            raw=raw,
        )
