"""URL validation for QA targets — http/https, allowed hosts, no private IPs."""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

from app.bookmarks.url_guard import UrlValidationError, normalize_url

MAX_URL_LENGTH = 2048


def is_private_host(hostname: str) -> bool:
    if hostname in ("localhost", "127.0.0.1", "0.0.0.0", "orchestrator", "ui", "searxng"):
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


def domain_from_url(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def validate_qa_url(raw: str, allowed_hosts: list[str] | None = None) -> str:
    """Normalize URL and ensure host is allowed and not private."""
    url = normalize_url(raw)
    host = domain_from_url(url)
    if is_private_host(host):
        raise UrlValidationError(f"Blocked private/internal host: {host}")
    if allowed_hosts:
        allowed = {h.lower().strip() for h in allowed_hosts if h.strip()}
        if allowed and host not in allowed:
            raise UrlValidationError(f"Host {host} not in project allowed_hosts")
    return url


def default_allowed_hosts(*urls: str) -> list[str]:
    hosts: set[str] = set()
    for u in urls:
        h = domain_from_url(u)
        if h:
            hosts.add(h)
    return sorted(hosts)
