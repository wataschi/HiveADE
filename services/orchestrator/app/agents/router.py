"""Agent role router with tool allowlists (builtin roles + custom agents)."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from enum import Enum

from app.agents.orchestration import ORCHESTRATION_TOOLS
from app.agents.prompts import load_prompt
from app.qa.browser_tools import BROWSER_TOOLS


class AgentRole(str, Enum):
    OPERATOR = "operator"
    SCOUT = "scout"
    RESEARCHER = "researcher"
    ANALYST = "analyst"
    REVIEWER = "reviewer"
    CHIEF_EDITOR = "chief_editor"
    GUIDE = "guide"
    AUDITOR = "auditor"
    WRITER = "writer"


# Shared tool sets
_MEMORY_READ = frozenset({"search_notes", "list_notes", "get_note"})
_MEMORY_WRITE = frozenset({"create_note", "add_link", "update_note", "add_tag", "rename_note", "delete_note"})
_MEMORY_GRAPH = frozenset({"find_backlinks", "suggest_connections", "get_graph", "list_tags"})
_KANBAN_READ = frozenset({"list_tasks", "list_board", "get_ready_tasks"})
_KANBAN_WRITE = frozenset({"create_task", "update_task_status"})
_WORKSPACE_READ = frozenset({"list_files", "read_file", "read_file_range", "search_code", "get_diff"})
_WORKSPACE_WRITE = frozenset({"write_file", "patch_file", "delete_file"})
_EXEC_FULL = frozenset({"run_command", "run_tests", "run_script", "git_push", "git_merge"})
_EXEC_NO_GIT = frozenset({"run_command", "run_tests", "run_script"})
_SERVER_TOOLS = frozenset({"start_server", "stop_server", "list_servers", "get_server_logs"})
_WEB_SEARCH = frozenset({"web_search", "fetch_url"})
_WEB_SEARCH_DEEP = frozenset({"web_search", "fetch_url", "fetch_url_js"})
_PIPELINE_CONTROL = frozenset({"start_pipeline", "get_pipeline_status", "cancel_pipeline"})
_BOOKMARKS_READ = frozenset(
    {
        "list_bookmarks",
        "search_bookmarks",
        "get_bookmark",
        "list_bookmark_categories",
        "list_bookmark_tags",
    }
)
_BOOKMARKS_WRITE = frozenset(
    {"create_bookmark", "update_bookmark", "delete_bookmark", "record_bookmark_open"}
)
_QA_READ = frozenset(
    {
        "list_qa_projects",
        "list_test_cases",
        "get_qa_run_status",
    }
)

_QA_EXPLORER_TOOLS = BROWSER_TOOLS
_QA_WRITE = frozenset(
    {
        "create_test_case",
        "start_exploration",
        "generate_test_cases",
        "start_qa_run",
    }
)

ALL_KNOWN_TOOLS = frozenset(
    _MEMORY_READ
    | _MEMORY_WRITE
    | _MEMORY_GRAPH
    | _KANBAN_READ
    | _KANBAN_WRITE
    | _BOOKMARKS_READ
    | _BOOKMARKS_WRITE
    | _QA_READ
    | _QA_WRITE
    | _QA_EXPLORER_TOOLS
    | _WORKSPACE_READ
    | _WORKSPACE_WRITE
    | _EXEC_FULL
    | _SERVER_TOOLS
    | _WEB_SEARCH_DEEP
    | ORCHESTRATION_TOOLS
    | frozenset({"run_memory_guardian"})
)

_OPERATOR_TOOLS = (
    _MEMORY_READ
    | _MEMORY_WRITE
    | _MEMORY_GRAPH
    | _KANBAN_READ
    | _KANBAN_WRITE
    | _BOOKMARKS_READ
    | _BOOKMARKS_WRITE
    | _QA_READ
    | _QA_WRITE
    | _WORKSPACE_READ
    | _WORKSPACE_WRITE
    | _EXEC_FULL
    | _SERVER_TOOLS
    | _WEB_SEARCH
    | ORCHESTRATION_TOOLS
)

DEEP_RESEARCH_TOOLS = (
    ALL_KNOWN_TOOLS
    - _BOOKMARKS_READ
    - _BOOKMARKS_WRITE
    - frozenset({"start_pipeline", "start_dev_pipeline", "get_dev_pipeline_status", "cancel_dev_pipeline"})
)

# ChiefEditor planning: workspace/memory context only — web fetch is Guide's job.
CHIEF_EDITOR_PLANNING_TOOLS = (
    _MEMORY_READ
    | _MEMORY_GRAPH
    | _KANBAN_READ
    | _WORKSPACE_READ
)

TOOL_ALLOWLIST: dict[AgentRole, frozenset[str]] = {
    AgentRole.OPERATOR: _OPERATOR_TOOLS,
    AgentRole.SCOUT: (
        _MEMORY_READ
        | _KANBAN_READ
        | _BOOKMARKS_READ
        | _WORKSPACE_READ
        | _PIPELINE_CONTROL
    ),
    AgentRole.RESEARCHER: (
        _MEMORY_READ
        | _MEMORY_WRITE
        | _MEMORY_GRAPH
        | _KANBAN_READ
        | _KANBAN_WRITE
        | _BOOKMARKS_READ
        | _BOOKMARKS_WRITE
        | _WORKSPACE_READ
        | _WORKSPACE_WRITE
        | _EXEC_NO_GIT
        | _WEB_SEARCH_DEEP
    ),
    AgentRole.ANALYST: (
        _MEMORY_READ
        | _MEMORY_WRITE
        | _MEMORY_GRAPH
        | _KANBAN_READ
        | _BOOKMARKS_READ
        | _BOOKMARKS_WRITE
        | _WORKSPACE_READ
        | _WORKSPACE_WRITE
        | _EXEC_NO_GIT
        | _WEB_SEARCH_DEEP
    ),
    AgentRole.REVIEWER: (
        _MEMORY_READ
        | frozenset({"create_note"})
        | _KANBAN_READ
        | _BOOKMARKS_READ
        | _WORKSPACE_READ
    ),
    AgentRole.CHIEF_EDITOR: DEEP_RESEARCH_TOOLS,
    AgentRole.GUIDE: DEEP_RESEARCH_TOOLS,
    AgentRole.AUDITOR: DEEP_RESEARCH_TOOLS,
    AgentRole.WRITER: DEEP_RESEARCH_TOOLS,
}

BUILTIN_ROLES = tuple(r.value for r in AgentRole)


@dataclass
class AgentProfile:
    role: str
    system_prompt: str
    allowed_tools: frozenset[str]
    model: str = "default"

    def can_use_tool(self, tool_name: str) -> bool:
        return tool_name in self.allowed_tools

    def resolve_model(self, settings) -> str:
        if self.model == "fast":
            return settings.llm_model_fast or settings.llm_model
        if self.model and self.model != "default":
            return self.model
        if self.role == AgentRole.SCOUT.value and settings.llm_model_fast:
            return settings.llm_model_fast
        return settings.llm_model


def role_name(role: AgentRole | str) -> str:
    return role.value if isinstance(role, AgentRole) else str(role)


def _load_custom_agent(name: str) -> AgentProfile | None:
    from app.sessions.store import session_store

    try:
        with session_store._conn() as con:
            row = con.execute(
                "SELECT * FROM custom_agents WHERE name = ? OR agent_id = ?",
                (name, name),
            ).fetchone()
    except sqlite3.Error:
        return None
    if not row:
        return None
    try:
        tools = json.loads(row["allowed_tools_json"] or "[]")
    except json.JSONDecodeError:
        tools = []
    allowed = frozenset(t for t in tools if t in ALL_KNOWN_TOOLS)
    return AgentProfile(
        role=row["name"],
        system_prompt=row["system_prompt"],
        allowed_tools=allowed,
        model=row["model"] or "default",
    )


def list_custom_agent_names() -> list[str]:
    from app.sessions.store import session_store

    try:
        with session_store._conn() as con:
            rows = con.execute("SELECT name FROM custom_agents ORDER BY name").fetchall()
        return [r["name"] for r in rows]
    except sqlite3.Error:
        return []


def get_profile(role: AgentRole | str) -> AgentProfile:
    name = role_name(role)
    if name == "qa-explorer":
        return AgentProfile(
            role=name,
            system_prompt=load_prompt("qa-explorer"),
            allowed_tools=_QA_EXPLORER_TOOLS,
        )
    if name == "qa-designer":
        return AgentProfile(
            role=name,
            system_prompt=load_prompt("qa-designer"),
            allowed_tools=frozenset(),
        )
    if name in BUILTIN_ROLES:
        builtin = AgentRole(name)
        return AgentProfile(
            role=name,
            system_prompt=load_prompt(name),
            allowed_tools=TOOL_ALLOWLIST[builtin],
        )
    custom = _load_custom_agent(name)
    if custom:
        return custom
    return AgentProfile(
        role=name,
        system_prompt=f"You are HiveSpan agent role: {name}.",
        allowed_tools=TOOL_ALLOWLIST[AgentRole.SCOUT],
    )


def model_for_role(role: AgentRole | str, settings) -> str:
    return get_profile(role).resolve_model(settings)
