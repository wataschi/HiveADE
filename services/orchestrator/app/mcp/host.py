"""MCP host — spawn bridge MCP servers via stdio."""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app.config import Settings
from app.bookmarks.local_api import BOOKMARK_TOOL_NAMES, LOCAL_TOOL_SPECS as BOOKMARK_LOCAL_SPECS
from app.bookmarks.local_api import call_tool as local_bookmark_call
from app.logging.structured import log_event
from app.memory.local_api import LOCAL_TOOL_SPECS, MEMORY_TOOL_NAMES, call_tool as local_memory_call

log = logging.getLogger("hiveade.mcp")

_MCP_TOOL_TIMEOUTS: dict[str, float] = {
    "web_search": 45.0,
    "search_internet": 45.0,
    "fetch_url": 60.0,
    "fetch_url_js": 120.0,
}
_DEFAULT_MCP_TOOL_TIMEOUT = 90.0


@dataclass
class ToolSpec:
    name: str
    server: str
    description: str
    input_schema: dict[str, Any]


class MCPHost:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._stack = AsyncExitStack()
        self._sessions: dict[str, ClientSession] = {}
        self._tool_index: dict[str, str] = {}
        self._tools: dict[str, ToolSpec] = {}
        self.failed_servers: set[str] = set()

    async def start(self) -> None:
        sandbox_path = "/app/sandbox-shared"
        pythonpath = os.environ.get("PYTHONPATH", "")
        if sandbox_path not in pythonpath:
            os.environ["PYTHONPATH"] = f"{sandbox_path}:{pythonpath}".strip(":")

        mem_args = self.settings.bridge_memory_args.split()
        mem_script = mem_args[-1] if mem_args else ""
        mem_dir = os.path.dirname(mem_script) or "/app/mcp-servers/bridge-memory"

        servers: list[tuple[str, str, list[str], dict[str, str]]] = [
            (
                "memory",
                self.settings.bridge_memory_command,
                mem_args,
                {
                    "MEMORY_DIR": self.settings.memory_dir,
                    "PYTHONPATH": f"{mem_dir}:{os.environ.get('PYTHONPATH', '')}".strip(":"),
                },
            ),
            (
                "kanban",
                self.settings.bridge_kanban_command,
                self.settings.bridge_kanban_args.split(),
                {"KANBAN_DB": self.settings.kanban_db},
            ),
            (
                "workspace",
                self.settings.bridge_workspace_command,
                self.settings.bridge_workspace_args.split(),
                {
                    "HIVEADE_WORKSPACE": self.settings.hiveade_workspace,
                    "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
                },
            ),
            (
                "exec",
                self.settings.bridge_exec_command,
                self.settings.bridge_exec_args.split(),
                {
                    "HIVEADE_WORKSPACE": self.settings.hiveade_workspace,
                    "SANDBOX_MODE": self.settings.sandbox_mode,
                    "SANDBOX_IMAGE": self.settings.sandbox_image,
                    "SANDBOX_SHARED": "/app/sandbox-shared",
                    "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
                },
            ),
            (
                "search",
                self.settings.bridge_search_command,
                self.settings.bridge_search_args.split(),
                {
                    "SEARXNG_URL": self.settings.searxng_url,
                    "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
                },
            ),
            (
                "bookmarks",
                self.settings.bridge_bookmarks_command,
                self.settings.bridge_bookmarks_args.split(),
                {
                    "BOOKMARKS_DB": self.settings.bookmarks_db,
                    "HIVEADE_APP_ROOT": "/app",
                    "PYTHONPATH": f"/app:{os.environ.get('PYTHONPATH', '')}".strip(":"),
                },
            ),
            (
                "qa",
                self.settings.bridge_qa_command,
                self.settings.bridge_qa_args.split(),
                {
                    "QA_DB": self.settings.qa_db,
                    "QA_EVIDENCE_DIR": self.settings.qa_evidence_dir,
                    "HIVEADE_APP_ROOT": "/app",
                    "PYTHONPATH": f"/app:{os.environ.get('PYTHONPATH', '')}".strip(":"),
                },
            ),
        ]

        for name, cmd, args, env_extra in servers:
            try:
                await self._connect_server(name, cmd, args, env_extra)
            except Exception as exc:
                log.exception("MCP server %s failed to start: %s", name, exc)
                self.failed_servers.add(name)

        self._register_local_memory_tools()
        self._register_local_bookmark_tools()

    def _register_local_bookmark_tools(self) -> None:
        """Реєструє bookmark-інструменти локально, якщо MCP bookmarks недоступний."""
        if "bookmarks" not in self.failed_servers and "list_bookmarks" in self._tool_index:
            return
        for name, meta in BOOKMARK_LOCAL_SPECS.items():
            if name in self._tools:
                continue
            self._tool_index[name] = "__local_bookmarks__"
            self._tools[name] = ToolSpec(
                name=name,
                server="__local_bookmarks__",
                description=meta["description"],
                input_schema=meta["input_schema"],
            )
        if "bookmarks" in self.failed_servers:
            log.warning(
                "MCP bookmarks bridge unavailable — bookmark tools use local store at %s",
                self.settings.bookmarks_db,
            )

    def _register_local_memory_tools(self) -> None:
        """Реєструє memory-інструменти на volume, якщо MCP memory недоступний."""
        if "memory" not in self.failed_servers and "list_notes" in self._tool_index:
            return
        for name, meta in LOCAL_TOOL_SPECS.items():
            if name in self._tools:
                continue
            self._tool_index[name] = "__local__"
            self._tools[name] = ToolSpec(
                name=name,
                server="__local__",
                description=meta["description"],
                input_schema=meta["input_schema"],
            )
        if "memory" in self.failed_servers:
            log.warning(
                "MCP memory bridge unavailable — memory tools use local volume at %s",
                self.settings.memory_dir,
            )

    async def _connect_server(
        self,
        name: str,
        command: str,
        args: list[str],
        env_extra: dict[str, str],
    ) -> None:
        env = os.environ.copy()
        env.update(env_extra)
        params = StdioServerParameters(command=command, args=args, env=env)
        read, write = await self._stack.enter_async_context(stdio_client(params))
        session = await self._stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        tools = await session.list_tools()
        self._sessions[name] = session
        for t in tools.tools:
            self._tool_index[t.name] = name
            self._tools[t.name] = ToolSpec(
                name=t.name,
                server=name,
                description=t.description or t.name,
                input_schema=t.inputSchema or {"type": "object", "properties": {}},
            )
        log.info("MCP server %s ready (%d tools)", name, len(tools.tools))

    async def stop(self) -> None:
        await self._stack.aclose()
        self._sessions.clear()
        self._tool_index.clear()
        self._tools.clear()
        self.failed_servers.clear()

    def get_tool_specs(self, allowed: set[str] | None = None) -> list[ToolSpec]:
        if allowed is None:
            return list(self._tools.values())
        return [self._tools[n] for n in self._tools if n in allowed]

    def openai_tools(self, allowed: set[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for spec in self.get_tool_specs(allowed):
            out.append(
                {
                    "type": "function",
                    "function": {
                        "name": spec.name,
                        "description": spec.description,
                        "parameters": spec.input_schema,
                    },
                }
            )
        return out

    async def _local_memory_tool(self, tool_name: str, arguments: dict[str, Any]) -> str:
        result = await asyncio.to_thread(local_memory_call, tool_name, arguments)
        return result

    async def _local_bookmark_tool(self, tool_name: str, arguments: dict[str, Any]) -> str:
        return await asyncio.to_thread(local_bookmark_call, tool_name, arguments)

    async def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None) -> str:
        args = arguments or {}
        if tool_name == "create_note" and self.settings.memory_create_dedup_enabled:
            return await self._local_memory_tool(tool_name, args)
        server = self._tool_index.get(tool_name)
        if server == "__local__":
            return await self._local_memory_tool(tool_name, args)
        if server == "__local_bookmarks__":
            return await self._local_bookmark_tool(tool_name, args)
        if not server:
            if tool_name in MEMORY_TOOL_NAMES:
                return await self._local_memory_tool(tool_name, args)
            if tool_name in BOOKMARK_TOOL_NAMES:
                return await self._local_bookmark_tool(tool_name, args)
            return f"ERROR: unknown tool: {tool_name}"
        session = self._sessions[server]
        timeout = _MCP_TOOL_TIMEOUTS.get(tool_name, _DEFAULT_MCP_TOOL_TIMEOUT)
        try:
            result = await asyncio.wait_for(session.call_tool(tool_name, args), timeout=timeout)
        except asyncio.TimeoutError:
            log_event("mcp_tool_timeout", tool=tool_name, server=server, timeout_s=timeout)
            return f"ERROR: {tool_name} timed out after {int(timeout)}s (SearXNG or MCP bridge may be slow)"
        except Exception as exc:
            if tool_name in MEMORY_TOOL_NAMES:
                log.warning("MCP %s failed, using local memory: %s", tool_name, exc)
                return await self._local_memory_tool(tool_name, args)
            if tool_name in BOOKMARK_TOOL_NAMES:
                log.warning("MCP %s failed, using local bookmarks: %s", tool_name, exc)
                return await self._local_bookmark_tool(tool_name, args)
            return f"ERROR: {tool_name} MCP error: {exc}"
        parts: list[str] = []
        for block in result.content:
            text = getattr(block, "text", None)
            if text:
                parts.append(text)
        out = "\n".join(parts) if parts else str(result)
        if tool_name in MEMORY_TOOL_NAMES:
            from app.memory.hooks import after_memory_tool_async

            after_memory_tool_async(tool_name, args, out)
        return out
