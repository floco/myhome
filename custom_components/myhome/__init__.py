"""My Home integration: chores due soon as a Home Assistant to-do list."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import MyHomeApi
from .coordinator import MyHomeCoordinator

PLATFORMS = [Platform.TODO]

type MyHomeConfigEntry = ConfigEntry[MyHomeCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: MyHomeConfigEntry) -> bool:
    session = async_get_clientsession(hass, verify_ssl=entry.data[CONF_VERIFY_SSL])
    api = MyHomeApi(session, entry.data[CONF_URL], entry.data[CONF_API_TOKEN])
    coordinator = MyHomeCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MyHomeConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_options_updated(hass: HomeAssistant, entry: MyHomeConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
