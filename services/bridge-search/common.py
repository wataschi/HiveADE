"""Shared helpers for bridge-search."""
from __future__ import annotations

import html
import ipaddress
import re
import socket
from urllib.parse import urlparse

import httpx

REQUEST_TIMEOUT = float(__import__("os").environ.get("SEARCH_TIMEOUT", "20"))


def is_private_host(hostname: str) -> bool:
    if hostname in ("localhost", "searxng", "orchestrator", "ui"):
        return True
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        return True
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return True
    return False


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    text = html.unescape(raw)
    return re.sub(r"\s+", " ", text).strip()


def validate_public_url(url: str) -> tuple[bool, str, str]:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False, f"ERROR: only http/https allowed, got: {parsed.scheme or '(none)'}", ""
    if not parsed.hostname or is_private_host(parsed.hostname):
        return False, f"ERROR: blocked host (private/internal): {parsed.hostname}", ""
    return True, "", parsed.hostname or ""
