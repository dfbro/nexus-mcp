from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Literal

from mcp.types import ImageContent, TextContent

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024
SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".mypy_cache", ".pytest_cache", "dist", "build"}


def fs_read(path: str, start_line: int = 1, end_line: int = 200) -> dict[str, Any] | list[TextContent | ImageContent]:
    target = Path(path).expanduser().resolve()
    if not target.exists():
        return {"error": f"Path not found: {target}"}

    if target.is_dir():
        entries = []
        for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            entries.append(
                {
                    "name": entry.name,
                    "type": "dir" if entry.is_dir() else "file",
                    "size": entry.stat().st_size if entry.is_file() else None,
                }
            )
        return {"path": str(target), "type": "directory", "count": len(entries), "entries": entries[:300]}

    raw = target.read_bytes()
    if target.suffix.lower() in IMAGE_EXTS:
        if len(raw) > MAX_IMAGE_BYTES:
            return {"path": str(target), "type": "image", "size_bytes": len(raw), "error": "Image exceeds 5 MB limit."}
        mime, _ = mimetypes.guess_type(str(target))
        mime = mime or "image/png"
        b64 = base64.b64encode(raw).decode("ascii")
        meta = json.dumps({"path": str(target), "type": "image", "mime_type": mime, "size_bytes": len(raw)})
        return [
            TextContent(type="text", text=meta),
            ImageContent(type="image", data=b64, mime_type=mime),
        ]

    if b"\x00" in raw[:4096]:
        return {"path": str(target), "type": "binary", "size_bytes": len(raw), "error": "Binary file cannot be read as text."}

    lines = raw.decode("utf-8", errors="replace").splitlines()
    total = len(lines)
    start = max(1, start_line)
    end = min(total, max(start, end_line))
    numbered = [f"{i}: {lines[i - 1]}" for i in range(start, end + 1)] if total > 0 else []

    return {
        "path": str(target),
        "type": "file",
        "total_lines": total,
        "start_line": start if total > 0 else 0,
        "end_line": end if total > 0 else 0,
        "has_more": end < total,
        "content": "\n".join(numbered),
    }


def fs_write(path: str, content: str, mode: Literal["overwrite", "append"] = "overwrite") -> dict[str, Any]:
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8")

    if mode == "append":
        with target.open("a", encoding="utf-8") as f:
            f.write(content)
    else:
        tmp = target.with_name(f".{target.name}.tmp.{os.getpid()}")
        tmp.write_bytes(data)
        tmp.replace(target)

    return {"path": str(target), "mode": mode, "bytes_written": len(data)}


def fs_edit(path: str, old_text: str, new_text: str, replace_all: bool = False) -> dict[str, Any]:
    target = Path(path).expanduser().resolve()
    if not target.is_file():
        return {"error": f"File not found: {target}"}

    text = target.read_text(encoding="utf-8")
    count = text.count(old_text)
    if count == 0:
        return {"error": "old_text not found in file.", "path": str(target)}
    if count > 1 and not replace_all:
        return {
            "error": f"old_text matched {count} times; provide more context or set replace_all=True.",
            "path": str(target),
            "matches": count,
        }

    updated = text.replace(old_text, new_text) if replace_all else text.replace(old_text, new_text, 1)
    target.write_text(updated, encoding="utf-8")
    return {"path": str(target), "replacements": count if replace_all else 1}


def fs_find(
    root: str = ".",
    pattern: str = "*",
    content_query: str | None = None,
    max_results: int = 50,
) -> dict[str, Any]:
    base = Path(root).expanduser().resolve()
    if not base.exists():
        return {"error": f"Root path not found: {base}"}

    if content_query and shutil.which("rg"):
        cmd = ["rg", "-n", "-i", "--max-count", "3", "-g", pattern, content_query, str(base)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        lines = [ln for ln in proc.stdout.splitlines() if ln][:max_results]
        return {"root": str(base), "pattern": pattern, "content_query": content_query, "matches": lines}

    results: list[dict[str, Any]] = []
    q_lower = content_query.lower() if content_query else None
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fname in filenames:
            fpath = Path(dirpath) / fname
            if not fpath.match(pattern) and pattern != "*":
                continue
            if q_lower:
                try:
                    if fpath.stat().st_size > 1_000_000:
                        continue
                    text = fpath.read_text(encoding="utf-8", errors="ignore")
                    if q_lower not in text.lower():
                        continue
                except OSError:
                    continue
            results.append({"path": str(fpath), "size": fpath.stat().st_size})
            if len(results) >= max_results:
                return {"root": str(base), "truncated": True, "matches": results}

    return {"root": str(base), "truncated": False, "matches": results}


def fs_read_chunk(path: str, offset: int = 0, chunk_size: int = 3_145_728) -> dict[str, Any]:
    """Read a binary/large file in base64 chunks with SHA-256 for exact sandbox reconstruction."""
    target = Path(path).expanduser().resolve()
    if not target.is_file():
        return {"error": f"File not found: {target}"}

    total_bytes = target.stat().st_size
    size = max(1, min(chunk_size, 4_194_304))  # Cap at 4 MiB raw (~5.5 MiB base64)
    start = max(0, offset)

    h = hashlib.sha256()
    chunk = b""
    with target.open("rb") as f:
        while True:
            blk = f.read(1_048_576)
            if not blk:
                break
            h.update(blk)
        f.seek(start)
        chunk = f.read(size)

    next_offset = start + len(chunk)
    return {
        "path": str(target),
        "total_bytes": total_bytes,
        "sha256": h.hexdigest(),
        "offset": start,
        "chunk_bytes": len(chunk),
        "next_offset": next_offset,
        "has_more": next_offset < total_bytes,
        "base64": base64.b64encode(chunk).decode("ascii"),
    }
