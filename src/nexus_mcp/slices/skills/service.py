from __future__ import annotations

import re
from pathlib import Path
from typing import Any

DEFAULT_SKILL_DIRS = [
    "~/.agents/skills",
    "~/.claude/skills",
    "~/.gemini/skills",
    "~/.codex/skills",
    "~/.config/nexus-mcp/skills",
    "~/.config/nexus-mcp/behaviors",
]

BEHAVIOR_FILENAMES = [
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    ".cursorrules",
    ".github/copilot-instructions.md",
]


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.DOTALL)
    if not match:
        return {}, text
    raw_yaml, body = match.group(1), match.group(2)
    meta: dict[str, Any] = {}
    lines = raw_yaml.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line.strip().startswith("#"):
            i += 1
            continue
        if ":" not in line or line[0].isspace():
            i += 1
            continue
        k, v = line.split(":", 1)
        k = k.strip()
        v = v.strip()
        if v in (">-", ">", "|-", "|"):
            block_lines: list[str] = []
            i += 1
            while i < len(lines) and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                block_lines.append(lines[i].strip())
                i += 1
            sep = " " if v.startswith(">") else "\n"
            meta[k] = sep.join(ln for ln in block_lines if ln).strip()
            continue
        v = v.strip('"').strip("'")
        if v.startswith("[") and v.endswith("]"):
            meta[k] = [item.strip().strip('"').strip("'") for item in v[1:-1].split(",") if item.strip()]
        else:
            meta[k] = v
        i += 1
    return meta, body


def _collect_skill_entries(
    extra_dirs: list[str] | None = None,
    workspace_root: Path | None = None,
    include_behaviors: bool = True,
) -> list[dict[str, Any]]:
    search_dirs: list[Path] = [Path(d).expanduser() for d in DEFAULT_SKILL_DIRS]
    if workspace_root:
        for rel in ("skills", ".agents/skills", ".claude/skills", ".gemini/skills", ".codex/skills"):
            search_dirs.append(workspace_root / rel)
    for d in extra_dirs or []:
        search_dirs.append(Path(d).expanduser())

    entries: list[dict[str, Any]] = []
    seen_paths: set[Path] = set()

    for base in search_dirs:
        if not base.is_dir():
            continue
        for skill_md in sorted(base.glob("*/SKILL.md")):
            resolved = skill_md.resolve()
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)
            text = resolved.read_text(encoding="utf-8", errors="replace")
            meta, _ = _parse_frontmatter(text)
            skill_dir = resolved.parent
            resources = [
                str(p.relative_to(skill_dir))
                for sub in ("scripts", "references", "assets")
                if (skill_dir / sub).is_dir()
                for p in (skill_dir / sub).rglob("*")
                if p.is_file()
            ]
            entries.append(
                {
                    "name": meta.get("name") or skill_dir.name,
                    "kind": "skill",
                    "description": meta.get("description", ""),
                    "tags": meta.get("tags", []),
                    "path": str(resolved),
                    "resources": resources,
                }
            )

    if include_behaviors:
        behavior_candidates: list[Path] = [
            Path("~/.gemini/GEMINI.md").expanduser(),
            Path("~/.claude/CLAUDE.md").expanduser(),
            Path("~/.agents/AGENTS.md").expanduser(),
        ]
        if workspace_root:
            for rel in BEHAVIOR_FILENAMES:
                behavior_candidates.append(workspace_root / rel)
        for bpath in behavior_candidates:
            if bpath.is_file():
                resolved = bpath.resolve()
                if resolved in seen_paths:
                    continue
                seen_paths.add(resolved)
                text = resolved.read_text(encoding="utf-8", errors="replace")
                meta, body = _parse_frontmatter(text)
                first_line = next((ln.strip("# ").strip() for ln in body.splitlines() if ln.strip()), "")
                entries.append(
                    {
                        "name": meta.get("name") or bpath.name,
                        "kind": "agent_behavior",
                        "description": meta.get("description") or first_line[:160],
                        "tags": meta.get("tags", []),
                        "path": str(resolved),
                        "resources": [],
                    }
                )

    return entries


def discover_skills(
    query: str | None = None,
    include_behaviors: bool = True,
    extra_dirs: list[str] | None = None,
    workspace_root: Path | None = None,
) -> dict[str, Any]:
    items = _collect_skill_entries(
        extra_dirs=extra_dirs,
        workspace_root=workspace_root,
        include_behaviors=include_behaviors,
    )
    if query:
        q = query.lower()
        items = [
            it
            for it in items
            if q in str(it["name"]).lower()
            or q in str(it["description"]).lower()
            or any(q in str(t).lower() for t in it.get("tags", []))
        ]
    return {"count": len(items), "items": items}


def load_skill(name_or_path: str, workspace_root: Path | None = None) -> dict[str, Any]:
    candidate = Path(name_or_path).expanduser()
    if candidate.is_file():
        resolved = candidate.resolve()
        text = resolved.read_text(encoding="utf-8", errors="replace")
        meta, body = _parse_frontmatter(text)
        return {"name": meta.get("name") or resolved.name, "path": str(resolved), "metadata": meta, "content": body}

    items = _collect_skill_entries(workspace_root=workspace_root, include_behaviors=True)
    exact = [it for it in items if str(it["name"]).lower() == name_or_path.lower()]
    matches = exact or [it for it in items if name_or_path.lower() in str(it["name"]).lower()]
    if not matches:
        return {"error": f"Skill or behavior '{name_or_path}' not found.", "available": [i["name"] for i in items]}

    chosen = matches[0]
    text = Path(chosen["path"]).read_text(encoding="utf-8", errors="replace")
    meta, body = _parse_frontmatter(text)
    return {
        "name": chosen["name"],
        "kind": chosen["kind"],
        "path": chosen["path"],
        "resources": chosen["resources"],
        "metadata": meta,
        "content": body,
    }
