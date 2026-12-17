"""URL safety checks for user-supplied websites.

These URLs are later fetched by the research workflow, so we reject anything that could be used
for SSRF (loopback, private/link-local ranges, single-label internal hostnames, non-HTTP schemes,
embedded credentials).
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

_BLOCKED_HOSTNAMES = {"localhost", "localhost.localdomain", "metadata.google.internal"}
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".corp")


class UnsafeURLError(ValueError):
    pass


def ensure_public_http_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"}:
        raise UnsafeURLError("URL must use http or https")
    if parts.username or parts.password:
        raise UnsafeURLError("URL must not contain credentials")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeURLError("URL must include a hostname")

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None

    if ip is not None:
        if not ip.is_global:
            raise UnsafeURLError("URL must point to a public host")
        return url

    if host in _BLOCKED_HOSTNAMES or host.endswith(_BLOCKED_SUFFIXES) or "." not in host:
        raise UnsafeURLError("URL must point to a public host")
    return url
