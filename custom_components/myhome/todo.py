"""The My Home chores to-do list entity."""

from __future__ import annotations

import asyncio
import logging

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import MyHomeConfigEntry
from .api import MyHomeAuthError, MyHomeConnectionError, MyHomeNotFoundError
from .const import CONF_DAYS_AHEAD, DEFAULT_DAYS_AHEAD, DOMAIN
from .coordinator import MyHomeCoordinator
from .items import build_items, chore_id_from_uid

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MyHomeConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([MyHomeChoresTodo(entry.runtime_data)])


class MyHomeChoresTodo(CoordinatorEntity[MyHomeCoordinator], TodoListEntity):
    """Chores overdue or due soon; ticking one completes it in My Home."""

    _attr_has_entity_name = True
    _attr_translation_key = "chores"
    _attr_supported_features = TodoListEntityFeature.UPDATE_TODO_ITEM

    def __init__(self, coordinator: MyHomeCoordinator) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{coordinator.home_id}_chores"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.home_id)},
            name=entry.title,
            manufacturer="My Home",
            entry_type=DeviceEntryType.SERVICE,
        )
        self._locks: dict[str, asyncio.Lock] = {}
        # uids completed successfully but possibly still in stale coordinator
        # data (e.g. the refresh after completing failed): hidden and refused.
        self._consumed: set[str] = set()
        # uids whose completion POST failed with an unknown outcome (it may have
        # landed): hidden and refused until a successful refresh shows the truth.
        self._uncertain: set[str] = set()

    def _all_items(self) -> list[TodoItem]:
        days = self.coordinator.config_entry.options.get(CONF_DAYS_AHEAD, DEFAULT_DAYS_AHEAD)
        return build_items(self.coordinator.data, dt_util.now(), days)

    @property
    def todo_items(self) -> list[TodoItem]:
        hidden = self._consumed | self._uncertain
        return [i for i in self._all_items() if i.uid not in hidden]

    @callback
    def _handle_coordinator_update(self) -> None:
        self._consumed &= {i.uid for i in self._all_items()}
        if self.coordinator.last_update_success:
            self._uncertain.clear()
        super()._handle_coordinator_update()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        if item.status != TodoItemStatus.COMPLETED:
            raise HomeAssistantError(
                "Only completing chores is supported from Home Assistant"
            )
        chore_id = chore_id_from_uid(item.uid)
        async with self._locks.setdefault(chore_id, asyncio.Lock()):
            # The uid carries the due date shown; once the chore is rescheduled
            # the uid is gone, so a duplicate completion is dropped here.
            if item.uid not in {i.uid for i in self.todo_items}:
                _LOGGER.debug("Ignoring completion of stale item %s", item.uid)
                return
            try:
                await self.coordinator.api.complete_chore(self.coordinator.home_id, chore_id)
            except MyHomeAuthError as err:
                self.coordinator.config_entry.async_start_reauth(self.hass)
                raise HomeAssistantError("Token lacks permission or is invalid") from err
            except MyHomeNotFoundError as err:
                await self.coordinator.async_refresh()
                raise HomeAssistantError("Chore no longer exists") from err
            except MyHomeConnectionError as err:
                # The POST may have landed (e.g. a timeout on the reply): retire
                # the uid until a successful refresh confirms the chore's state,
                # so a retry can't record a duplicate completion meanwhile.
                self._uncertain.add(item.uid)
                await self.coordinator.async_refresh()
                raise HomeAssistantError("My Home unreachable") from err
            self._consumed.add(item.uid)
            # Refresh inside the lock so a concurrent duplicate sees the new uid.
            await self.coordinator.async_refresh()
