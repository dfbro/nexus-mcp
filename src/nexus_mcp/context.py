from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from nexus_mcp.config import NexusConfig
from nexus_mcp.slices.assets.service import AssetRegistry
from nexus_mcp.slices.sessions.manager import SessionManager, WorkspaceSession


def missing_session_error(session_id: str) -> dict[str, Any]:
    return {
        "error": (
            f"Invalid or missing session_id '{session_id}'. "
            "You MUST call session_open(directory=...) first to select and lock a working directory."
        )
    }


@dataclass
class AppContext:
    config: NexusConfig
    sessions: SessionManager = field(default_factory=SessionManager)
    assets: AssetRegistry = field(default_factory=AssetRegistry)
    url_state: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if "base_url" not in self.url_state:
            self.url_state["base_url"] = (
                self.config.public_url or f"http://{self.config.host}:{self.config.port}"
            )

    def get_base_url(self) -> str:
        return self.url_state["base_url"]

    def require_session(self, session_id: str) -> tuple[WorkspaceSession | None, dict[str, Any] | None]:
        sess = self.sessions.get_session(session_id)
        if sess is None:
            return None, missing_session_error(session_id)
        return sess, None
