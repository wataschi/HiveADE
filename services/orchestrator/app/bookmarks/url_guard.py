"""URL validation and normalization for bookmarks (http/https only)."""
from __future__ import annotations

from urllib.parse import urlparse, urlunparse

MAX_URL_LENGTH = 2048
_ALLOWED_SCHEMES = frozenset({"http", "https"})


class UrlValidationError(ValueError):
    pass


def normalize_url(raw: str) -> str:
    """Validate and normalize a bookmark URL."""
    url = (raw or "").strip()
    if not url:
        raise UrlValidationError("URL is required")
    if len(url) > MAX_URL_LENGTH:
        raise UrlValidationError(f"URL exceeds {MAX_URL_LENGTH} characters")

    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise UrlValidationError("Only http and https URLs are allowed")
    if not parsed.netloc:
        raise UrlValidationError("URL must include a host")

    host = parsed.hostname or ""
    if not host:
        raise UrlValidationError("URL must include a host")

    netloc = parsed.netloc.lower()
    if parsed.port:
        default_port = 443 if scheme == "https" else 80
        if parsed.port == default_port:
            userinfo = parsed.username
            if parsed.password:
                userinfo = f"{parsed.username}:{parsed.password}" if parsed.username else ""
            if userinfo:
                netloc = f"{userinfo}@{host.lower()}"
            else:
                netloc = host.lower()

    normalized = urlunparse(
        (
            scheme,
            netloc,
            parsed.path or "",
            parsed.params,
            parsed.query,
            "",  # strip fragment
        )
    )
    return normalized


def domain_from_url(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""
