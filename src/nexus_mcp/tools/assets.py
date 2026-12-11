from __future__ import annotations

import asyncio
import hashlib
import mimetypes
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote


@dataclass
class PresignedAsset:
    token: str
    path: Path
    filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    expires_monotonic: float
    one_shot: bool


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1_048_576)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class AssetRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, PresignedAsset] = {}

    def _prune_locked(self, now: float) -> None:
        expired = [tok for tok, item in self._entries.items() if item.expires_monotonic <= now]
        for tok in expired:
            del self._entries[tok]

    async def register(
        self,
        path: str,
        base_url: str,
        ttl_seconds: int = 300,
        one_shot: bool = False,
        filename: str | None = None,
    ) -> dict[str, Any]:
        target = Path(path).expanduser().resolve()
        if not target.is_file():
            return {"error": f"File not found: {target}"}

        ttl = max(10, min(int(ttl_seconds), 3600))
        serve_name = Path(filename).name if filename else target.name
        mime_type, _ = mimetypes.guess_type(serve_name)
        mime_type = mime_type or "application/octet-stream"
        token = secrets.token_urlsafe(24)
        size_bytes = target.stat().st_size
        sha256 = await asyncio.to_thread(_sha256_file, target)

        now = time.monotonic()
        entry = PresignedAsset(
            token=token,
            path=target,
            filename=serve_name,
            mime_type=mime_type,
            size_bytes=size_bytes,
            sha256=sha256,
            expires_monotonic=now + ttl,
            one_shot=one_shot,
        )

        with self._lock:
            self._prune_locked(now)
            self._entries[token] = entry

        rel_path = f"/assets/{token}/{quote(serve_name)}"
        expires_at = (datetime.now(timezone.utc) + timedelta(seconds=ttl)).isoformat()
        clean_base = base_url.rstrip("/")

        return {
            "url": f"{clean_base}{rel_path}",
            "path_suffix": rel_path,
            "path": str(target),
            "filename": serve_name,
            "mime_type": mime_type,
            "size_bytes": size_bytes,
            "sha256": sha256,
            "ttl_seconds": ttl,
            "one_shot": one_shot,
            "expires_at": expires_at,
        }

    def consume(self, token: str, filename: str) -> PresignedAsset | None:
        now = time.monotonic()
        with self._lock:
            self._prune_locked(now)
            entry = self._entries.get(token)
            if entry is None or entry.filename != filename:
                return None
            if entry.one_shot:
                del self._entries[token]
            return entry
