"""Load agent system prompts from markdown files."""
from __future__ import annotations

from pathlib import Path

from app.config import settings


_SKILL_AUTHORING_ROLES = frozenset({"operator", "researcher", "analyst"})


def _agents_config_dir() -> Path:
    configured = Path(settings.agents_config_dir)
    if configured.is_dir():
        return configured
    return Path(__file__).resolve().parents[4] / "configs" / "agents"


def _skill_authoring_guide() -> str:
    path = _agents_config_dir() / "skill-authoring.md"
    if path.is_file():
        return path.read_text(encoding="utf-8")
    return ""


def load_prompt(role: str) -> str:
    agents_dir = _agents_config_dir()
    role_path = agents_dir / f"{role}.md"
    if role_path.is_file():
        text = role_path.read_text(encoding="utf-8")
    else:
        text = f"You are HiveSpan agent role: {role}."
    if role in _SKILL_AUTHORING_ROLES:
        guide = _skill_authoring_guide()
        if guide:
            text = f"{text}\n\n{guide}"
    return text
