from __future__ import annotations

import asyncio
import os
import pty
import secrets
import signal
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from nexus_mcp.slices.shell.compress import compress_shell_output

MAX_JOB_BUF_BYTES = 1_048_576  # 1 MiB cap per stream


@dataclass
class ShellJob:
    job_id: str
    session_id: str
    command: str
    cwd: str
    pty_mode: bool
    proc: asyncio.subprocess.Process
    master_fd: int | None = None
    out_buf: bytearray = field(default_factory=bytearray)
    err_buf: bytearray = field(default_factory=bytearray)
    total_out_bytes: int = 0
    total_err_bytes: int = 0
    started_at: float = field(default_factory=time.monotonic)
    exit_code: int | None = None
    done_event: asyncio.Event = field(default_factory=asyncio.Event)
    reader_tasks: list[asyncio.Task[None]] = field(default_factory=list)


_JOBS: dict[str, ShellJob] = {}


def _append_bounded(buf: bytearray, total_attr: str, job: ShellJob, chunk: bytes) -> None:
    buf.extend(chunk)
    setattr(job, total_attr, getattr(job, total_attr) + len(chunk))
    if len(buf) > MAX_JOB_BUF_BYTES:
        del buf[: len(buf) - MAX_JOB_BUF_BYTES]


def _slice_from_total(buf: bytearray, total_bytes: int, offset: int) -> tuple[bytes, int]:
    """Return unread bytes starting at absolute stream offset."""
    buf_start = total_bytes - len(buf)
    rel = max(0, offset - buf_start)
    return bytes(buf[rel:]), total_bytes


async def _drain_stream(stream: asyncio.StreamReader | None, job: ShellJob, is_err: bool) -> None:
    if stream is None:
        return
    buf = job.err_buf if is_err else job.out_buf
    attr = "total_err_bytes" if is_err else "total_out_bytes"
    while True:
        chunk = await stream.read(4096)
        if not chunk:
            break
        _append_bounded(buf, attr, job, chunk)


async def _drain_pty(job: ShellJob) -> None:
    if job.master_fd is None:
        return
    loop = asyncio.get_running_loop()
    fd = job.master_fd
    while True:
        try:
            chunk = await loop.run_in_executor(None, os.read, fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        if b"\x1b[6n" in chunk:
            try:
                os.write(fd, b"\x1b[1;1R")
            except OSError:
                pass
        _append_bounded(job.out_buf, "total_out_bytes", job, chunk)


async def _wait_job(job: ShellJob) -> None:
    try:
        rc = await job.proc.wait()
        job.exit_code = rc
        if job.master_fd is not None:
            try:
                os.close(job.master_fd)
            except OSError:
                pass
            job.master_fd = None
        if job.reader_tasks:
            await asyncio.gather(*job.reader_tasks, return_exceptions=True)
    finally:
        job.done_event.set()


def _format_job_slice(
    job: ShellJob,
    out_offset: int,
    err_offset: int,
    max_output_bytes: int,
    raw: bool,
    include_job_id: bool = True,
) -> dict[str, Any]:
    out_bytes, next_out = _slice_from_total(job.out_buf, job.total_out_bytes, out_offset)
    err_bytes, next_err = _slice_from_total(job.err_buf, job.total_err_bytes, err_offset)

    out_txt, out_trunc, out_stats = compress_shell_output(
        out_bytes, exit_code=job.exit_code, max_bytes=max_output_bytes, raw=raw
    )
    err_txt, err_trunc, err_stats = compress_shell_output(
        err_bytes, exit_code=job.exit_code, max_bytes=max_output_bytes, raw=raw
    )

    running = not job.done_event.is_set()
    res: dict[str, Any] = {
        "running": running,
        "duration_ms": int((time.monotonic() - job.started_at) * 1000),
        "cwd": job.cwd,
    }
    if include_job_id or running:
        res["job_id"] = job.job_id
    if job.exit_code is not None:
        res["exit_code"] = job.exit_code
    if running:
        res["next_offset"] = next_out
        if not job.pty_mode:
            res["next_err_offset"] = next_err
    if out_txt:
        res["stdout"] = out_txt
    if err_txt:
        res["stderr"] = err_txt
    if out_trunc or err_trunc:
        res["truncated"] = True

    total_raw = out_stats["raw_bytes"] + err_stats["raw_bytes"]
    total_out = out_stats["out_bytes"] + err_stats["out_bytes"]
    if total_raw > total_out and total_raw > 0:
        res["saved_pct"] = round((1.0 - (total_out / total_raw)) * 100.0, 1)
    return res


async def shell_exec(
    command: str,
    cwd: str | None = None,
    timeout: int = 30,
    env: dict[str, str] | None = None,
    max_output_bytes: int = 32768,
    raw: bool = False,
    background: bool = False,
    use_pty: bool = False,
    session_id: str = "default",
) -> dict[str, Any]:
    work_dir = str(Path(cwd).expanduser().resolve()) if cwd else os.getcwd()
    merged_env = dict(os.environ)
    if use_pty:
        merged_env.setdefault("TERM", "xterm-256color")
    if env:
        merged_env.update(env)

    master_fd: int | None = None
    slave_fd: int | None = None
    if use_pty:
        master_fd, slave_fd = pty.openpty()
        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=work_dir,
            env=merged_env,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            start_new_session=True,
            close_fds=True,
        )
        os.close(slave_fd)
    else:
        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=work_dir,
            env=merged_env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )

    job_id = f"job_{secrets.token_hex(3)}"
    job = ShellJob(
        job_id=job_id,
        session_id=session_id,
        command=command,
        cwd=work_dir,
        pty_mode=use_pty,
        proc=proc,
        master_fd=master_fd,
    )
    if use_pty:
        job.reader_tasks = [asyncio.create_task(_drain_pty(job))]
    else:
        job.reader_tasks = [
            asyncio.create_task(_drain_stream(proc.stdout, job, is_err=False)),
            asyncio.create_task(_drain_stream(proc.stderr, job, is_err=True)),
        ]
    asyncio.create_task(_wait_job(job))
    _JOBS[job_id] = job

    wait_sec = 0.2 if background else max(1, timeout)
    try:
        await asyncio.wait_for(job.done_event.wait(), timeout=wait_sec)
        # Finished within wait window: return clean result & remove completed job
        _JOBS.pop(job_id, None)
        res = _format_job_slice(job, 0, 0, max_output_bytes, raw, include_job_id=False)
        res.pop("running", None)
        return res
    except asyncio.TimeoutError:
        # Still running: keep alive in _JOBS for live polling & stdin!
        res = _format_job_slice(job, 0, 0, max_output_bytes, raw, include_job_id=True)
        if not background:
            res["auto_backgrounded"] = True
        return res


async def shell_job(
    session_id: str,
    action: Literal["poll", "send", "kill", "list"],
    job_id: str | None = None,
    input_text: str | None = None,
    offset: int = 0,
    err_offset: int = 0,
    max_output_bytes: int = 32768,
    raw: bool = False,
) -> dict[str, Any]:
    if action == "list":
        items = [
            {
                "job_id": j.job_id,
                "command": j.command[:100],
                "running": not j.done_event.is_set(),
                "exit_code": j.exit_code,
                "pty": j.pty_mode,
                "duration_ms": int((time.monotonic() - j.started_at) * 1000),
            }
            for j in _JOBS.values()
            if j.session_id == session_id
        ]
        return {"count": len(items), "jobs": items}

    if not job_id or job_id not in _JOBS:
        return {"error": f"Job '{job_id}' not found. Use shell_job(action='list') to see active jobs."}

    job = _JOBS[job_id]
    if job.session_id != session_id:
        return {"error": f"Job '{job_id}' belongs to a different session."}

    if action == "send":
        if job.done_event.is_set():
            return {"error": f"Job '{job_id}' already exited with code {job.exit_code}."}
        payload = (input_text or "").encode("utf-8")
        if job.pty_mode and job.master_fd is not None:
            os.write(job.master_fd, payload)
        elif job.proc.stdin is not None:
            job.proc.stdin.write(payload)
            await job.proc.stdin.drain()
        else:
            return {"error": "stdin is not available for this job."}
        # Brief wait to capture immediate response to stdin
        try:
            await asyncio.wait_for(job.done_event.wait(), timeout=0.2)
        except asyncio.TimeoutError:
            pass
        return _format_job_slice(job, offset, err_offset, max_output_bytes, raw)

    if action == "kill":
        if not job.done_event.is_set():
            try:
                os.killpg(os.getpgid(job.proc.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(job.done_event.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass
        res = _format_job_slice(job, offset, err_offset, max_output_bytes, raw)
        res["killed"] = True
        _JOBS.pop(job_id, None)
        return res

    # action == "poll"
    res = _format_job_slice(job, offset, err_offset, max_output_bytes, raw)
    if not res["running"]:
        _JOBS.pop(job_id, None)
    return res
