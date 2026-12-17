from __future__ import annotations

from urllib.parse import urlsplit


def normalize_email(value: str) -> str:
    return value.strip().lower()


def normalize_host(url: str) -> str:
    """Host without ``www.`` prefix, lower-cased; used to detect duplicate company websites."""
    host = (urlsplit(url).hostname or "").lower()
    return host.removeprefix("www.")
