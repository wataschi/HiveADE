"""Task mode routing: heuristics + optional LLM classification."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any

from app.config import settings

_RESEARCH_RE = re.compile(
    r"(?i)\b("
    r"дослід\w*|research|deep dive|глибок\w* аналіз|verify|перевір\w* джерел|"
    r"hypothesis|гіпотез|evidence|доказ\w*|literature review|systematic"
    r")\b"
)
_AGGREGATE_RE = re.compile(
    r"(?i)\b("
    r"агрег\w*|збер\w* в memory|запиш\w* в нотатк|онов\w* нотатк|"
    r"структур\w* інформаці\w*|extract|витяг\w*|summarize and save|"
    r"проаналіз\w* і (?:запиш|збер|онов)|organize.{0,20}notes"
    r")\b"
)
_QA_RE = re.compile(
    r"(?i)\b("
    r"що таке|what is|how does|поясни|explain|чому|why|коли|when|"
    r"скільки|how many|чи є|is there|tell me about|розкажи"
    r")\b"
)
_ACTION_RE = re.compile(
    r"(?i)\b("
    r"run_script|run_command|patch_file|write_file|create_task|update_task|"
    r"fix|debug|refactor|implement|pytest|npm|git|скрипт|запусти|виконай|"
    r"traceback|exception|stack trace"
    r")\b"
)
_EXECUTE_RE = re.compile(
    r"(?i)\b("
    r"проаналіз\w*|аналіз\w*|оптиміз\w*|optimize|optimiz|analyze|analysis|"
    r"зроби|зробить|налаштуй|онови|покращ|перероб|migrate|migrate|audit|"
    r"implement|build|setup|configure|deploy|integrat|"
    r"виправ\w*|збер\w*|запиш\w*|створи|додай|remove|delete|clean"
    r")\b"
)
_CODE_FENCE_RE = re.compile(r"```")


class TaskMode(str, Enum):
    AUTO = "auto"
    RESEARCH = "research"
    AGGREGATE = "aggregate"
    QA = "qa"
    ACTION = "action"


@dataclass
class ResolvedTaskMode:
    mode: TaskMode
    confidence: float = 1.0
    reasoning: str = "override"


def is_pure_question(message: str) -> bool:
    """True лише для коротких інформаційних питань без imperative-дій."""
    text = (message or "").strip()
    if not text:
        return True
    if _EXECUTE_RE.search(text) or _ACTION_RE.search(text) or _CODE_FENCE_RE.search(text):
        return False
    if len(text) >= settings.aggregate_chunk_threshold:
        return False
    if _RESEARCH_RE.search(text) or _AGGREGATE_RE.search(text):
        return False
    if "?" in text and _QA_RE.search(text):
        return len(text) < 400
    if _QA_RE.search(text) and len(text) < 120:
        return True
    return False


def _heuristic_mode(message: str) -> ResolvedTaskMode | None:
    text = (message or "").strip()
    if not text:
        return ResolvedTaskMode(TaskMode.QA, confidence=0.5, reasoning="empty message")

    if len(text) >= settings.aggregate_chunk_threshold:
        return ResolvedTaskMode(
            TaskMode.AGGREGATE,
            confidence=0.85,
            reasoning=f"input length {len(text)} >= threshold",
        )

    if _RESEARCH_RE.search(text):
        return ResolvedTaskMode(TaskMode.RESEARCH, confidence=0.8, reasoning="research keywords")

    if _AGGREGATE_RE.search(text):
        return ResolvedTaskMode(TaskMode.AGGREGATE, confidence=0.8, reasoning="aggregate keywords")

    if _EXECUTE_RE.search(text) or _ACTION_RE.search(text) or _CODE_FENCE_RE.search(text):
        return ResolvedTaskMode(TaskMode.ACTION, confidence=0.85, reasoning="execute/action task")

    if is_pure_question(text):
        return ResolvedTaskMode(TaskMode.QA, confidence=0.75, reasoning="pure question")

    return None


async def _llm_classify(host, message: str) -> ResolvedTaskMode:
    from app.llm.client import create_openai_client, extract_message, extract_text_content

    model = settings.llm_model_fast or settings.llm_model
    prompt = (
        "Classify the user task into exactly one mode:\n"
        "- research: deep multi-iteration investigation with evidence verification\n"
        "- aggregate: analyze large pasted text and update/create memory notes\n"
        "- qa: ONLY short informational question (what is X, explain Y) — no execution\n"
        "- action: any task requiring plan, tools, scripts, files, DB, kanban changes\n"
        "  (analyze, optimize, fix, implement, create, update, run, audit)\n\n"
        "Prefer action over qa when user asks to DO something, not just explain.\n"
        "Reply JSON only: {\"mode\": \"research|aggregate|qa|action\", "
        "\"confidence\": 0.0-1.0, \"reasoning\": \"...\"}\n\n"
        f"User message:\n{message[:4000]}"
    )
    client = create_openai_client()
    try:
        completion = await client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=200,
            temperature=0.1,
        )
        raw = extract_message(completion)[0]
        raw_text = extract_text_content(raw) if raw else ""
        data = json.loads(raw_text[raw_text.find("{") : raw_text.rfind("}") + 1])
        mode_str = str(data.get("mode", "action")).lower()
        mode_map = {
            "research": TaskMode.RESEARCH,
            "aggregate": TaskMode.AGGREGATE,
            "qa": TaskMode.QA,
            "action": TaskMode.ACTION,
        }
        mode = mode_map.get(mode_str, TaskMode.ACTION)
        if mode is TaskMode.QA and not is_pure_question(message):
            mode = TaskMode.ACTION
        return ResolvedTaskMode(
            mode=mode,
            confidence=float(data.get("confidence", 0.6)),
            reasoning=str(data.get("reasoning", "llm classifier")),
        )
    except Exception as exc:
        fallback = TaskMode.QA if is_pure_question(message) else TaskMode.ACTION
        return ResolvedTaskMode(
            fallback,
            confidence=0.4,
            reasoning=f"llm fallback: {exc}",
        )


async def resolve_task_mode(
    host,
    message: str,
    override: TaskMode | str = TaskMode.AUTO,
) -> ResolvedTaskMode:
    """Resolve effective task mode from UI override or auto classification."""
    if isinstance(override, str):
        try:
            override = TaskMode(override)
        except ValueError:
            override = TaskMode.AUTO

    if override is not TaskMode.AUTO:
        return ResolvedTaskMode(mode=override, confidence=1.0, reasoning="user override")

    heuristic = _heuristic_mode(message)
    if heuristic and heuristic.confidence >= 0.75:
        return heuristic

    llm_result = await _llm_classify(host, message)
    if heuristic and heuristic.confidence > llm_result.confidence:
        return heuristic
    if llm_result.mode is TaskMode.QA and not is_pure_question(message):
        return ResolvedTaskMode(
            TaskMode.ACTION,
            confidence=llm_result.confidence,
            reasoning=f"not pure question → execute ({llm_result.reasoning})",
        )
    return llm_result
