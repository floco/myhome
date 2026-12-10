"""Polling coordinator for the My Home chores document."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import MyHomeApi, MyHomeAuthError, MyHomeConnectionError, MyHomeNotFoundError
from .const import CONF_HOME_ID, DOMAIN, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)


class MyHomeCoordinator(DataUpdateCoordinator[dict]):
    """Fetch the chores document every SCAN_INTERVAL."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: MyHomeApi) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=SCAN_INTERVAL,
        )
        self.api = api
        self.home_id: str = entry.data[CONF_HOME_ID]

    async def _async_update_data(self) -> dict:
        try:
            return await self.api.get_chores(self.home_id)
        except MyHomeAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (MyHomeConnectionError, MyHomeNotFoundError) as err:
            raise UpdateFailed(str(err)) from err
