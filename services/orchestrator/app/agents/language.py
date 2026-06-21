"""Визначення мови запиту користувача та директива відповіді.

Евристика detect_language — для аналітики; фінальна відповідь користувачу
завжди українською (усі режими чату).
"""
from __future__ import annotations

import re

_CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`]+`")
_CYRILLIC_RE = re.compile(r"[а-яёіїєґА-ЯЁІЇЄҐ]")
_LATIN_RE = re.compile(r"[a-zA-Z]")
_UK_MARKERS_RE = re.compile(r"[іїєґІЇЄҐ]")
_RU_MARKERS_RE = re.compile(r"[ыэъёЫЭЪЁ]")
_EN_HINT_RE = re.compile(
    r"(?i)\b("
    r"the|and|for|with|please|help|fix|debug|show|list|what|how|why|can|you|"
    r"this|that|error|file|code|run|search|create|update|delete|implement|"
    r"write|read|parse|explain|thanks|hello|yes|no"
    r")\b"
)

FALLBACK_LANGUAGE = "українська"


def _strip_code(text: str) -> str:
    return _INLINE_CODE_RE.sub(" ", _CODE_BLOCK_RE.sub(" ", text or "")).strip()


def detect_language(text: str) -> str | None:
    """Назва мови запиту або None, якщо впевнено визначити неможливо."""
    t = _strip_code(text)
    if not t:
        return None
    cyr = len(_CYRILLIC_RE.findall(t))
    lat = len(_LATIN_RE.findall(t))
    if cyr == 0 and lat == 0:
        return None
    if cyr >= lat:
        if cyr < 2:
            return None
        uk = len(_UK_MARKERS_RE.findall(t))
        ru = len(_RU_MARKERS_RE.findall(t))
        if ru > uk:
            return "російська"
        return "українська"
    if cyr == 0 and (_EN_HINT_RE.search(t) or lat >= 4):
        return "англійська"
    if lat >= 12:
        return "англійська"
    return None


def resolve_response_language(primary: str, *, fallback: str | None = None) -> str:
    """Мова фінальної відповіді користувачу — завжди українська."""
    return FALLBACK_LANGUAGE


def final_language_directive(primary: str, *, fallback: str | None = None) -> str:
    """Директива: user-facing текст — завжди українською, незалежно від мови запиту."""
    response_lang = FALLBACK_LANGUAGE
    lines = [
        "КРИТИЧНО — мова відповіді користувачу:",
        f"- Усі пояснення, підсумки, списки кроків і коментарі для користувача пиши **{response_lang}** мовою.",
        "- Користувач може писати будь-якою мовою — відповідай українською незалежно від мови запиту.",
        "- Код, команди, JSON, шляхи файлів і сирий вивід інструментів залишай без перекладу.",
        "- Внутрішні міркування / tool-loop можуть бути англійською, але текст у content для користувача — лише "
        f"{response_lang}.",
        "- Не змішуй мови у фінальній відповіді (окрім цитат коду/команд).",
    ]
    return "\n".join(lines)


def working_language_directive() -> str:
    """Директива для проміжних фаз пайплайна: матеріал — англійською."""
    return (
        "Це проміжний етап пайплайна: твій результат побачить лише наступний "
        "агент, а не користувач. Ігноруй інші вказівки щодо мови відповіді — "
        "думай і формуй результат англійською для максимальної якості. "
        "Фінальну подачу українською мовою зробить останній агент."
    )
