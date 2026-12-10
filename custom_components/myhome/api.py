"""Thin async client for the My Home REST API."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

from .const import PROBE_CHORE_ID, REQUEST_TIMEOUT


class MyHomeError(Exception):
    """Base error talking to My Home."""


class MyHomeAuthError(MyHomeError):
    """The token is invalid or lacks permission (401/403)."""


class MyHomeConnectionError(MyHomeError):
    """My Home is unreachable or answered with something unexpected."""


class MyHomeNotFoundError(MyHomeError):
    """The requested resource does not exist (404)."""


class MyHomeApi:
    """Client for the parts of the My Home API the integration uses."""

    def __init__(self, session: aiohttp.ClientSession, url: str, token: str) -> None:
        self._session = session
        self._url = url.rstrip("/")
        self._token = token

    async def get_homes(self) -> list[dict]:
        return await self._request("GET", "/api/homes")

    async def get_chores(self, home_id: str) -> dict:
        return await self._request("GET", f"/api/homes/{home_id}/chores")

    async def complete_chore(self, home_id: str, chore_id: str) -> dict:
        return await self._request(
            "POST", f"/api/homes/{home_id}/chores/{chore_id}/complete", json={}
        )

    async def can_write(self, home_id: str) -> bool:
        """Return whether the token may complete chores (see PROBE_CHORE_ID)."""
        status, _body = await self._send(
            "POST", f"/api/homes/{home_id}/chores/{PROBE_CHORE_ID}/complete", json={}
        )
        if status == 404:
            return True
        if status == 403:
            return False
        if status == 401:
            raise MyHomeAuthError("Invalid API token")
        raise MyHomeConnectionError(f"Unexpected status {status} from write probe")

    async def _request(self, method: str, path: str, *, json: Any = None) -> Any:
        status, body = await self._send(method, path, json=json)
        if status in (401, 403):
            raise MyHomeAuthError(f"My Home rejected the token ({status})")
        if status == 404:
            raise MyHomeNotFoundError(path)
        if status >= 400:
            raise MyHomeConnectionError(f"My Home answered {status}")
        if body is None:
            raise MyHomeConnectionError("My Home did not answer with JSON")
        return body

    async def _send(
        self, method: str, path: str, *, json: Any = None
    ) -> tuple[int, Any]:
        """Send a request; return (status, parsed JSON body or None)."""
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                resp = await self._session.request(
                    method,
                    f"{self._url}{path}",
                    json=json,
                    headers={"Authorization": f"Bearer {self._token}"},
                )
                if resp.status >= 400:
                    return resp.status, None
                try:
                    body = await resp.json(content_type=None)
                except ValueError:
                    body = None
                return resp.status, body
        except (aiohttp.ClientError, TimeoutError) as err:
            raise MyHomeConnectionError(f"Cannot reach My Home: {err}") from err
