"""Tests for the My Home config, reauth and options flows."""

from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.myhome.api import (
    MyHomeAuthError,
    MyHomeConnectionError,
    MyHomeNotFoundError,
)
from custom_components.myhome.const import CONF_DAYS_AHEAD, CONF_HOME_ID, DOMAIN

API = "custom_components.myhome.config_flow.MyHomeApi"
USER_INPUT = {CONF_URL: "http://myhome:8000/", CONF_API_TOKEN: "tok", CONF_VERIFY_SSL: True}
ONE_HOME = [{"id": "h1", "name": "Home"}]
TWO_HOMES = [{"id": "h1", "name": "Home"}, {"id": "h2", "name": "Cabin"}]
ENTRY_DATA = {
    CONF_URL: "http://myhome:8000",
    CONF_API_TOKEN: "tok",
    CONF_VERIFY_SSL: True,
    CONF_HOME_ID: "h1",
}


@pytest.fixture(autouse=True)
def no_setup():
    with patch(
        "custom_components.myhome.async_setup_entry", return_value=True, create=True
    ):
        yield


def mock_api(homes=ONE_HOME, can_write=True):
    get_homes = AsyncMock(return_value=homes) if isinstance(homes, list) else AsyncMock(side_effect=homes)
    write = AsyncMock(return_value=can_write) if isinstance(can_write, bool) else AsyncMock(side_effect=can_write)
    return (
        patch(f"{API}.get_homes", get_homes),
        patch(f"{API}.can_write", write),
    )


async def start(hass):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )


async def test_single_home_creates_entry(hass):
    p1, p2 = mock_api()
    with p1, p2 as can_write:
        result = await start(hass)
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Home"
    assert result["data"] == ENTRY_DATA
    assert result["result"].unique_id == "h1"
    can_write.assert_awaited_once_with("h1")


async def test_multiple_homes_shows_picker_then_creates(hass):
    p1, p2 = mock_api(TWO_HOMES)
    with p1, p2:
        result = await start(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "home"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOME_ID: "h2"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Cabin"
    assert result["data"][CONF_HOME_ID] == "h2"


@pytest.mark.parametrize(
    ("exc", "error"),
    [
        (MyHomeAuthError, "invalid_auth"),
        (MyHomeConnectionError, "cannot_connect"),
        # A URL that isn't My Home (e.g. HA itself) answers 404 for /api/homes.
        (MyHomeNotFoundError, "cannot_connect"),
    ],
)
async def test_user_step_errors(hass, exc, error):
    p1, p2 = mock_api(exc("x"))
    with p1, p2:
        result = await start(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": error}


async def test_no_homes_aborts(hass):
    p1, p2 = mock_api([])
    with p1, p2:
        result = await start(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_homes"


async def test_read_only_token_rejected(hass):
    p1, p2 = mock_api(can_write=False)
    with p1, p2:
        result = await start(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "read_only"}


async def test_read_only_token_rejected_on_home_step(hass):
    p1, p2 = mock_api(TWO_HOMES, can_write=False)
    with p1, p2:
        result = await start(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOME_ID: "h1"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "home"
    assert result["errors"] == {"base": "read_only"}


async def test_duplicate_home_aborts(hass):
    MockConfigEntry(domain=DOMAIN, unique_id="h1", data=ENTRY_DATA).add_to_hass(hass)
    p1, p2 = mock_api()
    with p1, p2:
        result = await start(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_updates_token(hass):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="h1", data=ENTRY_DATA, title="Home")
    entry.add_to_hass(hass)
    p1, p2 = mock_api()
    with p1, p2 as can_write:
        result = await entry.start_reauth_flow(hass)
        assert result["step_id"] == "reauth_confirm"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_TOKEN: "new"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_API_TOKEN] == "new"
    can_write.assert_awaited_once_with("h1")


async def test_reauth_read_only_rejected(hass):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="h1", data=ENTRY_DATA, title="Home")
    entry.add_to_hass(hass)
    p1, p2 = mock_api(can_write=False)
    with p1, p2:
        result = await entry.start_reauth_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_TOKEN: "ro"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "read_only"}
    assert entry.data[CONF_API_TOKEN] == "tok"


async def test_options_days_ahead(hass):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="h1", data=ENTRY_DATA, title="Home")
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    with pytest.raises((InvalidData, vol.Invalid)):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_DAYS_AHEAD: 61}
        )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DAYS_AHEAD: 14}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {CONF_DAYS_AHEAD: 14}


async def test_reauth_wrong_server_is_cannot_connect(hass):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="h1", data=ENTRY_DATA, title="Home")
    entry.add_to_hass(hass)
    p1, p2 = mock_api(MyHomeNotFoundError("x"))
    with p1, p2:
        result = await entry.start_reauth_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_TOKEN: "new"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_ingress_url_is_cannot_connect(hass):
    p1, p2 = mock_api()
    with p1, p2:
        result = await start(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**USER_INPUT, CONF_URL: "http://ha:8123/api/hassio_ingress/abc123/"},
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
