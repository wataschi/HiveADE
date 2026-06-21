"""Heuristics for Cloudflare / bot-challenge pages during QA explore."""
from __future__ import annotations

from typing import Any

URL_MARKERS = (
    "__cf_chl",
    "cf_chl_rt_tk",
    "/cdn-cgi/challenge",
    "challenges.cloudflare.com",
)

TITLE_MARKERS = (
    "just a moment",
    "attention required",
    "checking your browser",
    "verify you are human",
    "один момент",
    "перевірка браузера",
)

JUNK_ELEMENT_LABELS = frozenset(
    {
        "cloudflare",
        "privacy",
        "terms",
        "terms of service",
        "cookie preferences",
        "cookies",
        "security",
        "performance",
    }
)


def bot_protection_reason(url: str = "", title: str = "") -> str | None:
    """Return reason string if URL/title look like a bot challenge page."""
    url_l = (url or "").lower()
    for marker in URL_MARKERS:
        if marker in url_l:
            return "cloudflare_url"
    title_l = (title or "").lower()
    for marker in TITLE_MARKERS:
        if marker in title_l:
            return "cloudflare_title"
    return None


def exploration_blocked_reason(exp: dict[str, Any]) -> str | None:
    """True when exploration evidence is unusable (bot wall, junk-only elements)."""
    for page in exp.get("pages_visited") or []:
        reason = bot_protection_reason(page.get("url", ""), page.get("title", ""))
        if reason:
            return (
                "Сайт показав Cloudflare/bot challenge замість контенту. "
                "Headless-браузер не може пройти перевірку автоматично."
            )

    verified = [e for e in (exp.get("elements") or []) if e.get("verified")]
    if not verified:
        return "Explore не знайшов жодного перевіреного елемента на цільовому сайті."

    if len(verified) <= 4 and len(exp.get("pages_visited") or []) <= 1:
        labels = {(e.get("label") or "").strip().lower() for e in verified}
        labels.discard("")
        if labels and labels.issubset(JUNK_ELEMENT_LABELS):
            return (
                "На сторінці лише служебні посилання (Cloudflare/Privacy) — "
                "реальний контент сайту недоступний для explore."
            )
    return None


def user_facing_bot_message(reason: str | None = None) -> str:
    base = (
        "Сайт захищений Cloudflare або іншим bot-check. "
        "Автоматичний explore у headless-браузері не бачить справжній контент."
    )
    hint = (
        " Спробуйте: відкрити сайт у звичайному браузері, пройти перевірку, "
        "або додати QA-проєкт з cookies/авторизацією (якщо доступно)."
    )
    if reason:
        return f"{base} ({reason}){hint}"
    return base + hint
