from __future__ import annotations

import re
from typing import Any

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
_SPINNER_LINE_RE = re.compile(r"^\s*[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏◐◓◑◒|/\\-]\s+.*$")


def strip_ansi_and_cr(text: str) -> str:
    """Remove ANSI escape sequences and resolve carriage-return spinner overwrites."""
    cleaned = _ANSI_RE.sub("", text)
    resolved_lines: list[str] = []
    for raw_line in cleaned.split("\n"):
        if "\r" in raw_line:
            # Keep only the final overwritten segment on carriage-return lines
            parts = [p for p in raw_line.split("\r") if p.strip()]
            raw_line = parts[-1] if parts else ""
        if _SPINNER_LINE_RE.match(raw_line):
            continue
        resolved_lines.append(raw_line.rstrip())
    return "\n".join(resolved_lines)


def compress_shell_output(
    data: bytes,
    exit_code: int | None = 0,
    max_bytes: int = 32768,
    raw: bool = False,
) -> tuple[str, bool, dict[str, Any]]:
    """RTK-style deterministic shell output compression (<2ms, zero LLM calls)."""
    raw_len = len(data)
    text = data.decode("utf-8", errors="replace")
    if raw:
        if raw_len <= max_bytes:
            return text, False, {"raw_bytes": raw_len, "out_bytes": raw_len, "saved_pct": 0.0}
        head = data[: max_bytes // 2].decode("utf-8", errors="replace")
        tail = data[-(max_bytes // 2) :].decode("utf-8", errors="replace")
        out = f"{head}\n... [truncated {raw_len - max_bytes} bytes] ...\n{tail}"
        return out, True, {"raw_bytes": raw_len, "out_bytes": len(out.encode("utf-8")), "saved_pct": 0.0}

    cleaned = strip_ansi_and_cr(text)
    lines = cleaned.splitlines()

    # Collapse consecutive duplicate lines and excess blank lines
    deduped: list[str] = []
    prev: str | None = None
    repeat_count = 0
    blank_run = 0

    def _flush_repeat() -> None:
        nonlocal repeat_count
        if repeat_count > 1 and deduped:
            deduped[-1] = f"{deduped[-1]}  (x{repeat_count})"
        repeat_count = 0

    for line in lines:
        if exit_code == 0 and line.startswith("npm notice"):
            continue
        if not line:
            _flush_repeat()
            prev = None
            blank_run += 1
            if blank_run <= 1:
                deduped.append("")
            continue
        blank_run = 0
        if line == prev:
            repeat_count += 1
        else:
            _flush_repeat()
            deduped.append(line)
            prev = line
            repeat_count = 1
    _flush_repeat()

    compressed = "\n".join(deduped).strip()
    comp_bytes = compressed.encode("utf-8")
    truncated = False
    if len(comp_bytes) > max_bytes:
        truncated = True
        half = max_bytes // 2
        head = comp_bytes[:half].decode("utf-8", errors="replace")
        tail = comp_bytes[-half:].decode("utf-8", errors="replace")
        compressed = f"{head}\n... [omitted {len(comp_bytes) - max_bytes} bytes] ...\n{tail}"
        comp_bytes = compressed.encode("utf-8")

    out_len = len(comp_bytes)
    saved_pct = round((1.0 - (out_len / raw_len)) * 100.0, 1) if raw_len > 0 else 0.0
    return compressed, truncated, {"raw_bytes": raw_len, "out_bytes": out_len, "saved_pct": max(0.0, saved_pct)}
