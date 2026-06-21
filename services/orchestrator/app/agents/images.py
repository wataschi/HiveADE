"""Зображення в чаті агента: валідація, збереження, OpenAI content parts.

Зображення приходять з UI як data URL (base64) і йдуть напряму у
vision-модель (LM Studio) через OpenAI-формат `image_url`. Файли
зберігаються на диску для відновлення історії сесії.
"""
from __future__ import annotations

import base64
import binascii
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.config import settings

_DATA_URL_RE = re.compile(r"^data:image/[a-z+.-]+;base64,(?P<b64>.+)$", re.DOTALL)

# Mime визначаємо за магічними байтами, а не за заголовком data URL (LLM01).
_MAGIC_TYPES: tuple[tuple[bytes, str, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png", "png"),
    (b"\xff\xd8\xff", "image/jpeg", "jpg"),
    (b"GIF87a", "image/gif", "gif"),
    (b"GIF89a", "image/gif", "gif"),
)

_SAFE_FILENAME_RE = re.compile(r"^[a-f0-9-]+\.(png|jpg|gif|webp)$")


@dataclass
class StoredImage:
    filename: str
    mime: str
    data_url: str


class ImageValidationError(ValueError):
    pass


def _sniff(data: bytes) -> tuple[str, str]:
    for magic, mime, ext in _MAGIC_TYPES:
        if data.startswith(magic):
            return mime, ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    raise ImageValidationError("unsupported image format (allowed: png, jpeg, webp, gif)")


def _decode(data_url: str) -> bytes:
    m = _DATA_URL_RE.match(data_url.strip())
    if not m:
        raise ImageValidationError("expected base64 image data URL")
    try:
        return base64.b64decode(m.group("b64"), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ImageValidationError(f"invalid base64 payload: {exc}") from exc


def _session_dir(session_id: str) -> Path:
    # session_id генерується сервером (uuid4), але нормалізуємо на всякий випадок
    safe_sid = re.sub(r"[^a-zA-Z0-9-]", "_", session_id)
    return Path(settings.uploads_dir) / safe_sid


def store_image_bytes(session_id: str, data: bytes, *, ext: str = "jpg") -> StoredImage | None:
    """Зберегти сирі байти зображення (напр. Playwright screenshot) для vision-циклу verify."""
    if not data or len(data) > settings.max_image_bytes:
        return None
    try:
        mime, sniff_ext = _sniff(data)
        ext = sniff_ext
    except ImageValidationError:
        if ext not in ("jpg", "jpeg"):
            return None
        mime = "image/jpeg"
        ext = "jpg"
    filename = f"{uuid.uuid4()}.{ext}"
    target_dir = _session_dir(session_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / filename).write_bytes(data)
    return StoredImage(
        filename=filename,
        mime=mime,
        data_url=f"data:{mime};base64,{base64.b64encode(data).decode()}",
    )


def validate_and_store(images: list[str], session_id: str) -> list[StoredImage]:
    """Перевірити та зберегти зображення; повертає метадані для LLM і історії.

    Ліміти кількості/розміру — захист від token-exhaustion (LLM04).
    """
    if len(images) > settings.max_images_per_message:
        raise ImageValidationError(
            f"too many images: {len(images)} > {settings.max_images_per_message}"
        )

    stored: list[StoredImage] = []
    target_dir = _session_dir(session_id)
    for raw in images:
        data = _decode(raw)
        if len(data) > settings.max_image_bytes:
            raise ImageValidationError(
                f"image too large: {len(data)} bytes > {settings.max_image_bytes}"
            )
        mime, ext = _sniff(data)
        filename = f"{uuid.uuid4()}.{ext}"
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / filename).write_bytes(data)
        stored.append(
            StoredImage(
                filename=filename,
                mime=mime,
                data_url=f"data:{mime};base64,{base64.b64encode(data).decode()}",
            )
        )
    return stored


def image_part(data_url: str) -> dict:
    """OpenAI multimodal content part для chat completions."""
    return {"type": "image_url", "image_url": {"url": data_url}}


def is_safe_filename(filename: str) -> bool:
    return bool(_SAFE_FILENAME_RE.match(filename))


def load_image_data_url(session_id: str, filename: str) -> str | None:
    """Підвантажити збережене зображення як data URL (для image-історії)."""
    if not is_safe_filename(filename):
        return None
    path = _session_dir(session_id) / filename
    if not path.is_file():
        return None
    data = path.read_bytes()
    try:
        mime, _ = _sniff(data)
    except ImageValidationError:
        return None
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def image_file_path(session_id: str, filename: str) -> Path | None:
    """Шлях до файлу зображення для віддачі через HTTP (history rendering)."""
    if not is_safe_filename(filename):
        return None
    path = _session_dir(session_id) / filename
    return path if path.is_file() else None
