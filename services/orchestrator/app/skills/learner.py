"""Трекер error→fix і фонова генерація скілів.

SkillTracker живе один запуск агента (run_agent_loop):
- observe() — для кожного результату інструмента: при помилці шукає схожі
  скіли (хінт у контекст; інструкція читається з memory-нотатки, повʼязані
  скіли підтягуються через wikilinks), рахує повтори однієї помилки
  (тригер авто веб-пошуку); при успіху після помилки фіксує пару error→fix;
- finalize() — у фоні перетворює зафіксовані пари на скіли: LLM-генерація
  швидкою моделлю + markdown-нотатка в BridgeMemory зі звʼязками.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.config import settings
from app.logging.structured import log_event
from app.memory.naming import normalize_skill_title
from app.skills import notes as skill_notes
from app.skills.signature import ErrorSignature, analyze_tool_result, jaccard
from app.skills.store import skill_store

_MAX_ARGS_CHARS = 1500
_LINKED_INSTRUCTION_CHARS = 400
_REPEAT_SIMILARITY = 0.6
_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)
# Інструменти, успіх яких може закрити пару error→fix (включно з міжінструментовим)
_EXEC_TOOLS = frozenset({"run_script", "run_command", "run_tests"})
_WEB_TOOLS = frozenset({"fetch_url", "web_search"})
# Інструменти, перед якими перевіряємо скіли (preflight)
_PREFLIGHT_TOOLS = frozenset({"run_script", "run_command", "write_file", "run_tests"})

_GEN_SYSTEM_PROMPT = (
    "Ти — генератор еталонних skill-уроків для агента HiveSpan (sandbox + Memory). "
    "На вході JSON: невдалий виклик (failed_args), текст помилки (error), "
    "успішний виклик (fixed_args). "
    "Сформуй УЗАГАЛЬНЕНИЙ урок — не копіюй JSON fixed_args і не вказуй випадкові "
    "пути (.hiveade-scratch/run-*.sh), UUID, line numbers. "
    "Зберігай конкретику: назви модулів/пакетів, команд, інструментів, патерни коду. "
    "instruction — СТРУКТУРОВАНИЙ блок (українською, до 400 символів):\n"
    "WHEN: умова / узагальнений тригер помилки\n"
    "WHY: одна причина (чому в HiveSpan: немає утиліти, allowlist, sandbox…)\n"
    "DO: конкретна альтернатива — який інструмент, команда або код\n"
    "NOT: що не робити (опційно, 1 рядок)\n"
    "title — до 60 символів, СТРОГО формат «SKILL: {узагальнений тригер} → {дія}» "
    "(як name/description Claude Skills: WHAT+WHEN, action-oriented). "
    "Без «Помилка», «Fix», «done», без шляхів/UUID у title. "
    "Slug буде skill-{kebab-case} автоматично.\n"
    'Відповідь — СУВОРО валідний JSON без markdown: {"title": "...", "instruction": "..."}.'
)


@dataclass
class ObserveResult:
    hint: str | None = None
    # Запит для авто веб-пошуку: помилка повторилася N разів без виправлення
    web_query: str | None = None


@dataclass
class _Failure:
    tool: str
    args: dict[str, Any]
    sig: ErrorSignature


@dataclass
class _FixPair:
    failure: _Failure
    fixed_args: dict[str, Any]


@dataclass
class _Repeat:
    sig: ErrorSignature
    count: int = 1
    searched: bool = False


@dataclass
class SkillTracker:
    session_id: str
    role: str
    _open_failures: dict[str, list[_Failure]] = field(default_factory=dict)
    _last_failure: _Failure | None = None
    _fix_pairs: list[_FixPair] = field(default_factory=list)
    _repeats: list[_Repeat] = field(default_factory=list)
    _hints_given: int = 0
    _hinted_skill_ids: set[str] = field(default_factory=set)
    _hinted_note_ids: set[str] = field(default_factory=set)
    _preflight_seen: set[str] = field(default_factory=set)

    def _can_pair_fix(self, success_tool: str, failure_tool: str) -> bool:
        """Успіх success_tool може виправити помилку failure_tool."""
        if success_tool == failure_tool:
            return True
        if failure_tool in _EXEC_TOOLS and success_tool in (_EXEC_TOOLS | _WEB_TOOLS):
            return True
        return False

    def _record_fix_pair(self, failure: _Failure, fixed_args: dict[str, Any]) -> None:
        if len(self._fix_pairs) >= settings.skills_max_learn_per_run:
            return
        self._fix_pairs.append(_FixPair(failure=failure, fixed_args=fixed_args))
        if self._last_failure is failure:
            self._last_failure = None
        tool_list = self._open_failures.get(failure.tool)
        if tool_list and tool_list[-1] is failure:
            tool_list.pop()
            if not tool_list:
                self._open_failures.pop(failure.tool, None)

    def observe(self, tool: str, args: dict[str, Any], result_text: str) -> ObserveResult:
        """Обробити результат інструмента: хінт та/або запит веб-пошуку."""
        if not settings.skills_enabled:
            return ObserveResult()
        try:
            sig = analyze_tool_result(tool, result_text)
        except Exception:
            return ObserveResult()

        if not sig.is_error or sig.kind == "syntax-error":
            failure: _Failure | None = None
            failures = self._open_failures.get(tool)
            if failures:
                failure = failures[-1]
                self._open_failures.pop(tool, None)
            elif self._last_failure and self._can_pair_fix(tool, self._last_failure.tool):
                failure = self._last_failure
            if failure:
                self._record_fix_pair(failure, args)
            return ObserveResult()

        if sig.kind == "syntax-error":
            return ObserveResult()

        failure = _Failure(tool, args, sig)
        self._last_failure = failure
        self._open_failures.setdefault(tool, []).append(failure)
        return ObserveResult(
            hint=self._build_hint(sig, tool),
            web_query=self._track_repeat(sig),
        )

    def proactive_context_for_user(self, user_message: str) -> str:
        """Контекст релевантних скілів для system prompt (на початку запуску)."""
        if not settings.skills_enabled:
            return ""
        matches = skill_store.find_relevant(user_message, limit=3)
        lines = self._format_skill_lines(matches, prefix="proactive", skip_hinted=True)
        if not lines:
            return ""
        return (
            "[relevant-skills] Релевантні скіли з Memory для цього запиту "
            "(перевір перед написанням коду або виконанням команд):\n"
            + "\n".join(lines)
        )

    def preflight_before_exec(
        self,
        tool: str,
        args: dict[str, Any],
        user_message: str = "",
    ) -> str | None:
        """Перед run_script/run_command/write_file: блокує виконання, якщо є скіли."""
        if not settings.skills_enabled or tool not in _PREFLIGHT_TOOLS:
            return None
        key = _tool_args_key(tool, args)
        if key in self._preflight_seen:
            return None
        code_text = _tool_text(tool, args).strip()
        if not code_text and not user_message.strip():
            return None
        # Спочатку матчимо код/команду (не змішуємо з user_message — це знижує Jaccard)
        matches = []
        if code_text:
            matches = skill_store.find_relevant(
                code_text,
                tool=tool,
                limit=2,
                threshold=settings.skills_preflight_threshold,
            )
        if not matches and user_message.strip():
            matches = skill_store.find_relevant(
                user_message,
                tool=tool,
                limit=2,
                threshold=settings.skills_match_threshold,
            )
        lines = self._format_skill_lines(matches, prefix="preflight", skip_hinted=False)
        if not lines:
            return None
        self._preflight_seen.add(key)
        log_event(
            "skill_preflight",
            session_id=self.session_id,
            tool=tool,
            skills=[m.skill_id for m in matches],
        )
        return (
            "[skill-preflight] Перед виконанням знайдено релевантні скіли в Memory. "
            "Виконання відкладено — урахуй підказки і виклич інструмент знову "
            "з виправленим кодом або командою:\n"
            + "\n".join(lines)
        )

    def _format_skill_lines(
        self,
        matches,
        *,
        prefix: str,
        skip_hinted: bool = True,
    ) -> list[str]:
        lines: list[str] = []
        for m in matches:
            if skip_hinted and m.skill_id in self._hinted_skill_ids:
                continue
            instruction = self._instruction_for(m)
            if instruction is None:
                continue
            self._hinted_skill_ids.add(m.skill_id)
            if m.note_id:
                self._hinted_note_ids.add(m.note_id)
            skill_store.record_use(m.skill_id)
            lines.append(f"• «{m.title}»: {instruction}")
            log_event(
                f"skill_{prefix}",
                session_id=self.session_id,
                skill_id=m.skill_id,
                note_id=m.note_id,
                score=m.score,
            )
            if m.note_id:
                for linked_line in self._linked_lines(m.note_id):
                    lines.append(linked_line)
        return lines

    # ── Повтори однієї помилки → авто веб-пошук ──────────────────────

    def _track_repeat(self, sig: ErrorSignature) -> str | None:
        for entry in self._repeats:
            same_kind = bool(sig.kind) and sig.kind == entry.sig.kind
            if same_kind and jaccard(sig.tokens, entry.sig.tokens) >= _REPEAT_SIMILARITY:
                entry.count += 1
                if entry.count >= settings.skills_web_search_after and not entry.searched:
                    entry.searched = True
                    return sig.query or sig.core
                return None
        self._repeats.append(_Repeat(sig=sig))
        return None

    # ── Хінти зі скілів ──────────────────────────────────────────────

    def _instruction_for(self, match) -> str | None:
        """Інструкція скіла; канонічне джерело — memory-нотатка.

        None — нотатку видалив користувач, скіл прибирається зі сховища.
        """
        if not match.note_id:
            return match.instruction
        body = skill_notes.read_instruction(match.note_id)
        if body is None:
            skill_store.delete_skill(match.skill_id)
            log_event("skill_removed_with_note", skill_id=match.skill_id, note_id=match.note_id)
            return None
        return body or match.instruction

    def _linked_lines(self, note_id: str, limit: int = 2) -> list[str]:
        """Повʼязані скіли (wikilinks нотатки) — теж у контекст."""
        lines: list[str] = []
        for linked_id in skill_notes.linked_skill_notes(note_id):
            if len(lines) >= limit:
                break
            if linked_id in self._hinted_note_ids:
                continue
            body = skill_notes.read_instruction(linked_id)
            if not body:
                continue
            self._hinted_note_ids.add(linked_id)
            linked = skill_store.find_by_note(linked_id)
            title = linked["title"] if linked else linked_id.replace(".md", "")
            lines.append(f"• (повʼязаний скіл) «{title}»: {body[:_LINKED_INSTRUCTION_CHARS]}")
        return lines

    def _build_hint(self, sig: ErrorSignature, tool: str) -> str | None:
        if self._hints_given >= settings.skills_max_hints_per_run:
            return None
        lines: list[str] = []
        for m in skill_store.find_matching(sig, tool):
            if m.skill_id in self._hinted_skill_ids or m.note_id in self._hinted_note_ids:
                continue
            instruction = self._instruction_for(m)
            if instruction is None:
                continue
            self._hinted_skill_ids.add(m.skill_id)
            if m.note_id:
                self._hinted_note_ids.add(m.note_id)
            skill_store.record_use(m.skill_id)
            lines.append(f"• «{m.title}»: {instruction}")
            log_event(
                "skill_injected",
                session_id=self.session_id,
                skill_id=m.skill_id,
                note_id=m.note_id,
                tool=tool,
                score=m.score,
            )
            if m.note_id:
                lines.extend(self._linked_lines(m.note_id))
        if not lines:
            return None
        self._hints_given += 1
        return (
            "[learned-skill] Схожа помилка вже траплялася. Підказки з бази скілів:\n"
            + "\n".join(lines)
        )

    async def finalize_async(
        self,
        on_event: Callable[..., Awaitable[None]] | None = None,
    ) -> None:
        """Згенерувати скіли із зафіксованих пар error→fix (чекає завершення)."""
        if not settings.skills_enabled or not self._fix_pairs:
            return
        pairs, self._fix_pairs = self._fix_pairs, []
        await _learn_from_pairs(self.session_id, self.role, pairs, on_event=on_event)

    def finalize(self) -> None:
        """Синхронний fallback: фонова задача, якщо немає running loop."""
        if not settings.skills_enabled or not self._fix_pairs:
            return
        pairs, self._fix_pairs = self._fix_pairs, []
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            log_event(
                "skill_finalize_no_loop",
                session_id=self.session_id,
                pairs=len(pairs),
            )
            return
        loop.create_task(_learn_from_pairs(self.session_id, self.role, pairs))


def _tool_text(tool: str, args: dict[str, Any]) -> str:
    parts: list[str] = []
    if tool == "run_script":
        parts.append(str(args.get("code") or ""))
    elif tool == "run_command":
        parts.append(str(args.get("cmd") or ""))
    elif tool == "write_file":
        parts.append(str(args.get("path") or ""))
        parts.append(str(args.get("content") or ""))
    elif tool == "run_tests":
        parts.append(str(args.get("suite") or ""))
    return "\n".join(p for p in parts if p)


def _tool_args_key(tool: str, args: dict[str, Any]) -> str:
    try:
        payload = json.dumps(args, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        payload = str(args)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    return f"{tool}:{digest}"


def _truncate_args(args: dict[str, Any]) -> str:
    try:
        text = json.dumps(args, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(args)
    if len(text) > _MAX_ARGS_CHARS:
        text = text[:_MAX_ARGS_CHARS] + "…[truncated]"
    return text


def _fallback_skill(pair: _FixPair) -> tuple[str, str]:
    sig = pair.failure.sig
    trigger = sig.core[:120] or sig.kind or "невідома помилка"
    title = f"{trigger[:45]} → apply fix pattern"[:60]
    fix_hint = _truncate_args(pair.fixed_args)[:200]
    instruction = (
        f"WHEN: інструмент {pair.failure.tool} і помилка «{trigger[:100]}»\n"
        f"WHY: типова помилка sandbox або некоректні аргументи\n"
        f"DO: використай успішний патерн: {fix_hint}\n"
        f"NOT: не повторюй той самий невдалий виклик без змін"
    )
    return title, instruction


def _parse_generated(text: str) -> tuple[str, str] | None:
    m = _JSON_BLOCK_RE.search(text or "")
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    title = str(data.get("title", "")).strip()
    instruction = str(data.get("instruction", "")).strip()
    if not title or not instruction:
        return None
    clean = normalize_skill_title(title).removeprefix("SKILL:").strip()
    return clean, instruction[: settings.skills_instruction_max_chars]


async def _generate_skill_text(pair: _FixPair) -> tuple[str, str]:
    """LLM-генерація уроку; fallback — детермінований текст із пари."""
    from app.llm.client import create_openai_client, extract_message, extract_text_content

    payload = {
        "tool": pair.failure.tool,
        "failed_args": _truncate_args(pair.failure.args),
        "error": pair.failure.sig.raw[:1200],
        "fixed_args": _truncate_args(pair.fixed_args),
    }
    client = create_openai_client()
    model = settings.llm_model_fast or settings.llm_model
    try:
        completion = await asyncio.wait_for(
            client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": _GEN_SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ],
                max_tokens=512,
            ),
            timeout=settings.skills_generation_timeout,
        )
        message, _ = extract_message(completion)
        if message:
            parsed = _parse_generated(extract_text_content(message))
            if parsed:
                return parsed
    except Exception as exc:
        log_event("skill_generation_llm_failed", error=str(exc))
    return _fallback_skill(pair)


async def _emit_skill_chat(
    on_event: Callable[..., Awaitable[None]] | None,
    event_type: str,
    **data: Any,
) -> None:
    if on_event:
        await on_event(event_type, **data)


async def _learn_from_pairs(
    session_id: str,
    role: str,
    pairs: list[_FixPair],
    *,
    on_event: Callable[..., Awaitable[None]] | None = None,
) -> None:
    for pair in pairs:
        sig = pair.failure.sig
        try:
            title, instruction = await _generate_skill_text(pair)
            duplicate_id = skill_store.find_duplicate(sig)
            if duplicate_id:
                existing = skill_store.get_skill(duplicate_id)
                note_id = (existing or {}).get("note_id") or ""
                if note_id:
                    try:
                        skill_notes.update_instruction(note_id, instruction)
                    except OSError as exc:
                        log_event("skill_note_update_failed", session_id=session_id, error=str(exc))
                skill_store.update_from_fix(
                    duplicate_id,
                    title=title,
                    instruction=instruction,
                )
                log_event(
                    "skill_updated",
                    session_id=session_id,
                    role=role,
                    skill_id=duplicate_id,
                    note_id=note_id,
                    tool=pair.failure.tool,
                    error_kind=sig.kind,
                    title=title,
                )
                await _emit_skill_chat(
                    on_event,
                    "skill_updated",
                    skill_id=duplicate_id,
                    title=title,
                    instruction=instruction,
                    note_id=note_id,
                    tool=pair.failure.tool,
                    error_kind=sig.kind,
                )
                continue

            related = skill_store.list_related(error_kind=sig.kind, tool=pair.failure.tool)
            note_id = ""
            try:
                note_id = skill_notes.create_skill_note(
                    title=title,
                    instruction=instruction,
                    error_core=sig.core,
                    error_kind=sig.kind,
                    tool=pair.failure.tool,
                    related_note_ids=[r["note_id"] for r in related],
                )
            except OSError as exc:
                log_event("skill_note_failed", session_id=session_id, error=str(exc))
            skill_id, created = skill_store.add_skill(
                title=title,
                instruction=instruction,
                sig=sig,
                tool=pair.failure.tool,
                note_id=note_id,
            )
            event_type = "skill_learned" if created else "skill_updated"
            log_event(
                event_type,
                session_id=session_id,
                role=role,
                skill_id=skill_id,
                note_id=note_id,
                tool=pair.failure.tool,
                error_kind=sig.kind,
                title=title,
            )
            await _emit_skill_chat(
                on_event,
                event_type,
                skill_id=skill_id,
                title=title,
                instruction=instruction,
                note_id=note_id,
                tool=pair.failure.tool,
                error_kind=sig.kind,
            )
            if note_id:
                from app.memory.hooks import reindex_note_sync

                reindex_note_sync(note_id)
        except Exception as exc:
            log_event("skill_learning_failed", session_id=session_id, error=str(exc))
