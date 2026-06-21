"""Перевірка write_file: знання/скіли — у Memory, не у workspace."""
from __future__ import annotations

import re
from pathlib import PurePosixPath

# Розширення, де очікується програмний код або конфіг проєкту.
_CODE_EXTENSIONS = frozenset(
    {
        ".py",
        ".js",
        ".ts",
        ".jsx",
        ".tsx",
        ".mjs",
        ".cjs",
        ".svelte",
        ".vue",
        ".go",
        ".rs",
        ".java",
        ".kt",
        ".c",
        ".cpp",
        ".h",
        ".hpp",
        ".cs",
        ".rb",
        ".php",
        ".swift",
        ".sql",
        ".sh",
        ".bash",
        ".ps1",
        ".css",
        ".scss",
        ".less",
        ".html",
        ".htm",
        ".xml",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".env.example",
        ".dockerfile",
        ".gradle",
        ".lock",
    }
)

# Шляхи/імена, типові для нотаток і скілів у workspace (заборонено).
_PATH_HINTS = re.compile(
    r"(^|/)(skills?|notes?|memory|knowledge|docs/skills?|\.hivememory)(/|$)|"
    r"skill[-_]|[-_]skill\.|\.skill\.",
    re.IGNORECASE,
)

# Вміст, схожий на skill-нотатку або markdown-документацію знань.
_CONTENT_HINTS = re.compile(
    r"(?i)"
    r"(\bskill\s*[:：]|#+\s*skill\b|tags:\s*[^\n]*\bskill\b|"
    r"##\s*інструкція|learned[- ]skill|error→fix|error->fix|"
    r"\[\[skills-index\]\]|\*\*помилка:\*\*)"
)


def workspace_write_blocked(path: str, content: str) -> str | None:
    """None — дозволено; інакше текст помилки для агента."""
    rel = PurePosixPath(path.replace("\\", "/"))
    suffix = rel.suffix.lower()

    if suffix in _CODE_EXTENSIONS:
        return None

    path_str = rel.as_posix()
    if _PATH_HINTS.search(path_str):
        return _error("шлях схожий на нотатку/скіл")

    if suffix in {".md", ".txt", ".rst", ".adoc", ".markdown"} or not suffix:
        if _CONTENT_HINTS.search(content):
            return _error("вміст схожий на skill-нотатку або документацію знань")

    # Markdown без коду — типово knowledge, не workspace (README — виняток за явним запитом).
    if suffix == ".md" and not _looks_like_project_readme(rel, content):
        if _is_mostly_prose(content):
            return _error("markdown-документація має бути в Memory (create_note)")

    return None


def _looks_like_project_readme(rel: PurePosixPath, content: str) -> bool:
    name = rel.name.lower()
    if name in {"readme.md", "changelog.md", "license.md", "contributing.md"}:
        return True
    # Корінь проєktу — можливий README за явним запитом користувача.
    return len(rel.parts) == 1 and name == "readme.md"


def _is_mostly_prose(content: str) -> bool:
    text = content.strip()
    if len(text) < 80:
        return False
    code_fence = text.count("```")
    if code_fence >= 2 and code_fence % 2 == 0:
        # Є блоки коду — можливо tutorial у repo; все одно обережно.
        prose = re.sub(r"```[\s\S]*?```", "", text)
        return len(prose.strip()) > len(text) * 0.4
    return True


def _error(reason: str) -> str:
    return (
        f"ERROR: write_file заблоковано ({reason}). "
        "Workspace — лише для програмного коду, скриптів і конфігурації проєкту, "
        "або коли користувач явно просить текстовий файл у репозиторії. "
        "Скіли, уроки, дослідження та інші знання зберігай у Memory: "
        "create_note(title, content, tags='skill,...') і одразу add_link "
        "(або wikilinks [[note]] у тексті) до skills-index та повʼязаних нотаток. "
        "Після error→fix система вже створює skill-нотатку автоматично — не дублюй у файлах."
    )
