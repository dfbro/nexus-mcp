from __future__ import annotations

import json
import os
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class WorkspaceSession:
    session_id: str
    root_dir: str
    cwd: str
    label: str | None = None
    strict_root: bool = False
    env: dict[str, str] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    last_used_at: float = field(default_factory=time.time)


class SessionManager:
    def __init__(self, state_file: Path | None = None) -> None:
        default_state = Path(
            os.getenv("NEXUS_SESSION_FILE", "~/.local/state/nexus-mcp/sessions.json")
        ).expanduser()
        self.state_file = state_file or default_state
        self._lock = threading.Lock()
        self._sessions: dict[str, WorkspaceSession] = {}
        self._load()

    def _load(self) -> None:
        if not self.state_file.is_file():
            return
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for sid, item in raw.items():
                    if isinstance(item, dict) and "root_dir" in item:
                        self._sessions[sid] = WorkspaceSession(**item)
        except Exception:
            pass

    def _save(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {sid: asdict(s) for sid, s in self._sessions.items()}
        tmp = self.state_file.with_name(f".{self.state_file.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)

    def open_session(
        self,
        directory: str,
        label: str | None = None,
        strict_root: bool = False,
        create_if_missing: bool = False,
    ) -> dict[str, Any]:
        target = Path(directory).expanduser().resolve()
        if not target.exists():
            if create_if_missing:
                target.mkdir(parents=True, exist_ok=True)
            else:
                return {"error": f"Directory not found: {target}. Pass create_if_missing=True to create it."}
        if not target.is_dir():
            return {"error": f"Path is not a directory: {target}"}

        sid = f"sess_{secrets.token_hex(4)}"
        now = time.time()
        session = WorkspaceSession(
            session_id=sid,
            root_dir=str(target),
            cwd=str(target),
            label=label,
            strict_root=strict_root,
            created_at=now,
            last_used_at=now,
        )
        with self._lock:
            self._sessions[sid] = session
            self._save()
        return {
            "session_id": sid,
            "root_dir": session.root_dir,
            "cwd": session.cwd,
            "label": session.label,
            "strict_root": session.strict_root,
        }

    def get_session(self, session_id: str) -> WorkspaceSession | None:
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is not None:
                sess.last_used_at = time.time()
                self._save()
            return sess

    def list_sessions(self) -> dict[str, Any]:
        with self._lock:
            items = sorted(self._sessions.values(), key=lambda s: s.last_used_at, reverse=True)
            return {
                "count": len(items),
                "sessions": [
                    {
                        "session_id": s.session_id,
                        "label": s.label,
                        "root_dir": s.root_dir,
                        "cwd": s.cwd,
                        "strict_root": s.strict_root,
                        "last_used_at": s.last_used_at,
                    }
                    for s in items
                ],
            }

    def close_session(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            removed = self._sessions.pop(session_id, None)
            if removed is None:
                return {"error": f"Session '{session_id}' not found."}
            self._save()
            return {"closed": True, "session_id": session_id, "root_dir": removed.root_dir}

    def resolve_path(self, session: WorkspaceSession, raw_path: str) -> Path:
        p = Path(raw_path).expanduser()
        resolved = p.resolve() if p.is_absolute() else (Path(session.cwd) / p).resolve()
        if session.strict_root:
            root = Path(session.root_dir).resolve()
            if not resolved.is_relative_to(root):
                raise PermissionError(f"Path '{resolved}' escapes locked session root '{root}'.")
        return resolved
