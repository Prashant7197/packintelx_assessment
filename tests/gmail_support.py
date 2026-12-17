"""Helpers for Gmail tests. Everything here talks to the MOCK Google app in-process."""

from __future__ import annotations

import html
import re
from urllib.parse import urlencode, urlsplit

import httpx

from tools.mock_google import server as mock_google

API = "/api/v1"


def google_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=mock_google.app), base_url="http://google.test")


async def browser_consent(
    authorization_url: str, account: str, *, decision: str = "allow", drop_scopes: tuple[str, ...] = ()
) -> str:
    """Act as the user's browser on the (mock) Google consent page. Returns the redirect URL."""
    async with google_client() as browser:
        page = await browser.get(authorization_url)
        assert page.status_code == 200, page.text
        fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', page.text))
        scopes = [s for s in re.findall(r'name="scope" value="([^"]+)"', page.text) if s not in drop_scopes]
        form = [(k, html.unescape(v)) for k, v in fields.items()]
        form += [("email", account), ("decision", decision)] + [("scope", s) for s in scopes]
        resp = await browser.post(
            "/o/oauth2/v2/approve", content=urlencode(form),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert resp.status_code == 302, resp.text
        return resp.headers["location"]


async def follow_callback(client: httpx.AsyncClient, redirect_url: str) -> httpx.Response:
    parts = urlsplit(redirect_url)
    return await client.get(f"{parts.path}?{parts.query}")


async def connect_gmail(client: httpx.AsyncClient, customer: dict, account: str, **kw) -> httpx.Response:
    r = await client.post(f"{API}/email-connections/gmail/authorize", json={"login_hint": account},
                          headers=customer["headers"])
    assert r.status_code == 200, r.text
    return await follow_callback(client, await browser_consent(r.json()["authorization_url"], account, **kw))
