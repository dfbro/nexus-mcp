from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def load_dotenv(dotenv_path: Path | None = None) -> None:
    """Load key=value pairs from .env without overriding existing env vars."""
    candidates = [dotenv_path] if dotenv_path else [Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"]
    for path in candidates:
        if not path or not path.is_file():
            continue
        for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, val)
        break


load_dotenv()


@dataclass
class NexusConfig:
    host: str = field(default_factory=lambda: os.getenv("NEXUS_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(os.getenv("NEXUS_PORT", "8010")))
    auth_token: str | None = field(default_factory=lambda: os.getenv("NEXUS_AUTH_TOKEN") or None)
    stateless_http: bool = field(
        default_factory=lambda: os.getenv("NEXUS_STATELESS_HTTP", "true").lower() in ("1", "true", "yes")
    )
    json_response: bool = field(
        default_factory=lambda: os.getenv("NEXUS_JSON_RESPONSE", "false").lower() in ("1", "true", "yes")
    )
    workspace_root: Path = field(
        default_factory=lambda: Path(os.getenv("NEXUS_WORKSPACE_ROOT", os.getcwd())).expanduser().resolve()
    )
    max_output_bytes: int = field(default_factory=lambda: int(os.getenv("NEXUS_MAX_OUTPUT_BYTES", "32768")))
    log_level: str = field(default_factory=lambda: os.getenv("NEXUS_LOG_LEVEL", "INFO").upper())
    public_url: str | None = field(
        default_factory=lambda: (os.getenv("NEXUS_PUBLIC_URL") or "").rstrip("/") or None
    )
