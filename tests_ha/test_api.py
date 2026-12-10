"""Tests for the My Home REST client."""

import aiohttp
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.myhome.api import (
    MyHomeApi,
    MyHomeAuthError,
    MyHomeConnectionError,
    MyHomeNotFoundError,
)

BASE = "http://myhome:8000"
CHORES = f"{BASE}/api/homes/h1/chores"
PROBE = f"{BASE}/api/homes/h1/chores/__probe__/complete"


def _api(hass: HomeAssistant, url: str = BASE) -> MyHomeApi:
    return MyHomeApi(async_get_clientsession(hass), url, "tok")


async def test_get_homes_sends_bearer(hass, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.get(f"{BASE}/api/homes", json=[{"id": "h1", "name": "Home"}])
    homes = await _api(hass, BASE + "/").get_homes()
    assert homes == [{"id": "h1", "name": "Home"}]
    _method, url, _data, headers = aioclient_mock.mock_calls[0]
    assert str(url) == f"{BASE}/api/homes"
    assert headers["Authorization"] == "Bearer tok"


@pytest.mark.parametrize("status", [401, 403])
async def test_get_chores_auth_error(hass, aioclient_mock, status):
    aioclient_mock.get(CHORES, status=status)
    with pytest.raises(MyHomeAuthError):
        await _api(hass).get_chores("h1")


async def test_complete_chore_posts_and_returns(hass, aioclient_mock):
    aioclient_mock.post(f"{CHORES}/c1/complete", json={"id": "c1", "nextDueDate": "x"})
    result = await _api(hass).complete_chore("h1", "c1")
    assert result == {"id": "c1", "nextDueDate": "x"}
    method, url, data, _headers = aioclient_mock.mock_calls[0]
    assert method == "POST"
    assert str(url) == f"{CHORES}/c1/complete"
    assert data == {}


async def test_complete_chore_404_is_not_found(hass, aioclient_mock):
    aioclient_mock.post(f"{CHORES}/c1/complete", status=404)
    with pytest.raises(MyHomeNotFoundError):
        await _api(hass).complete_chore("h1", "c1")


async def test_500_is_connection_error(hass, aioclient_mock):
    aioclient_mock.get(CHORES, status=500)
    with pytest.raises(MyHomeConnectionError):
        await _api(hass).get_chores("h1")


async def test_client_error_is_connection_error(hass, aioclient_mock):
    aioclient_mock.get(CHORES, exc=aiohttp.ClientError())
    with pytest.raises(MyHomeConnectionError):
        await _api(hass).get_chores("h1")


async def test_timeout_is_connection_error(hass, aioclient_mock):
    aioclient_mock.get(CHORES, exc=TimeoutError())
    with pytest.raises(MyHomeConnectionError):
        await _api(hass).get_chores("h1")


async def test_non_json_body_is_connection_error(hass, aioclient_mock):
    aioclient_mock.get(
        f"{BASE}/api/homes",
        text="<html>login</html>",
        headers={"Content-Type": "text/html"},
    )
    with pytest.raises(MyHomeConnectionError):
        await _api(hass).get_homes()


async def test_can_write_404_true(hass, aioclient_mock):
    aioclient_mock.post(PROBE, status=404)
    assert await _api(hass).can_write("h1") is True
    assert str(aioclient_mock.mock_calls[0][1]).endswith("/chores/__probe__/complete")


async def test_can_write_403_false(hass, aioclient_mock):
    aioclient_mock.post(PROBE, status=403)
    assert await _api(hass).can_write("h1") is False


async def test_can_write_401_raises_auth(hass, aioclient_mock):
    aioclient_mock.post(PROBE, status=401)
    with pytest.raises(MyHomeAuthError):
        await _api(hass).can_write("h1")
