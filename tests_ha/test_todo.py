"""Tests for setup, polling and the chores to-do entity."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.exceptions import HomeAssistantError
from homeassistant.components.todo import TodoItem, TodoItemStatus
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.myhome.api import (
    MyHomeAuthError,
    MyHomeConnectionError,
    MyHomeNotFoundError,
)
from custom_components.myhome.const import CONF_DAYS_AHEAD, CONF_HOME_ID, DOMAIN

API = "custom_components.myhome.api.MyHomeApi"
ENTITY = "todo.home_chores"
DATA = {
    CONF_URL: "http://myhome:8000",
    CONF_API_TOKEN: "tok",
    CONF_VERIFY_SSL: True,
    CONF_HOME_ID: "h1",
}


def chore(cid, due, name):
    return {"id": cid, "name": name, "emoji": "", "nextDueDate": due, "description": ""}


DOC_DUE = {
    "chores": [
        chore("c1", "2026-12-11T00:00:00Z", "Vacuum"),
        chore("c8", "2026-12-17T00:00:00Z", "Windows"),
    ],
    "assignments": [],
    "completions": [],
}
DOC_RESCHEDULED = {
    **DOC_DUE,
    "chores": [chore("c1", "2026-12-25T00:00:00Z", "Vacuum"), DOC_DUE["chores"][1]],
}


@pytest.fixture
async def tz(hass, freezer):
    await hass.config.async_set_time_zone("Europe/Brussels")
    freezer.move_to("2026-12-09T09:00:00+00:00")


@pytest.fixture
def api():
    get_chores = AsyncMock(return_value=DOC_DUE)
    complete = AsyncMock(return_value={})
    with patch(f"{API}.get_chores", get_chores), patch(f"{API}.complete_chore", complete):
        yield get_chores, complete


@pytest.fixture
def entry(hass):
    e = MockConfigEntry(domain=DOMAIN, unique_id="h1", data=DATA, title="Home")
    e.add_to_hass(hass)
    return e


@pytest.fixture
async def loaded(hass, tz, api, entry):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def get_items(hass):
    resp = await hass.services.async_call(
        "todo", "get_items", {"entity_id": ENTITY}, blocking=True, return_response=True
    )
    return resp[ENTITY]["items"]


async def update(hass, uid, status="completed"):
    await hass.services.async_call(
        "todo",
        "update_item",
        {"entity_id": ENTITY, "item": uid, "status": status},
        blocking=True,
    )


def entity(hass):
    return hass.data["entity_components"]["todo"].get_entity(ENTITY)


async def test_entity_lists_due_soon_items(hass, loaded):
    items = await get_items(hass)
    assert [(i["uid"], i["summary"], i["due"]) for i in items] == [
        ("c1@2026-12-11#0", "Vacuum", "2026-12-11")
    ]
    assert hass.states.get(ENTITY).state == "1"


async def test_complete_calls_api_and_refreshes(hass, loaded, api):
    get_chores, complete = api
    get_chores.side_effect = [DOC_RESCHEDULED]
    await update(hass, "c1@2026-12-11#0")
    complete.assert_awaited_once_with("h1", "c1")
    assert get_chores.await_count == 2
    assert await get_items(hass) == []


async def test_uncheck_rejected(hass, loaded, api):
    with pytest.raises(
        HomeAssistantError, match="^Only completing chores is supported from Home Assistant$"
    ):
        await update(hass, "c1@2026-12-11#0", status="needs_action")
    api[1].assert_not_awaited()


async def test_concurrent_duplicate_completes_once(hass, loaded, api):
    get_chores, complete = api

    started, release = asyncio.Event(), asyncio.Event()

    async def slow_complete(*_args):
        started.set()
        await release.wait()
        return {}

    complete.side_effect = slow_complete
    get_chores.return_value = DOC_RESCHEDULED
    item = TodoItem(uid="c1@2026-12-11#0", summary="Vacuum", status=TodoItemStatus.COMPLETED)
    ent = entity(hass)
    both = asyncio.gather(ent.async_update_todo_item(item), ent.async_update_todo_item(item))
    await started.wait()
    for _ in range(5):  # let the second call reach the lock while the first is in flight
        await asyncio.sleep(0)
    release.set()
    await both
    complete.assert_awaited_once_with("h1", "c1")


async def test_complete_auth_error_starts_reauth(hass, loaded, api):
    api[1].side_effect = MyHomeAuthError("x")
    with pytest.raises(HomeAssistantError, match="^Token lacks permission or is invalid$"):
        await update(hass, "c1@2026-12-11#0")
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_complete_deleted_chore(hass, loaded, api):
    get_chores, complete = api
    complete.side_effect = MyHomeNotFoundError("x")
    with pytest.raises(HomeAssistantError, match="^Chore no longer exists$"):
        await update(hass, "c1@2026-12-11#0")
    assert get_chores.await_count == 2


async def test_complete_unreachable(hass, loaded, api):
    api[1].side_effect = MyHomeConnectionError("x")
    with pytest.raises(HomeAssistantError, match="^My Home unreachable$"):
        await update(hass, "c1@2026-12-11#0")


async def test_setup_retries_when_unreachable(hass, tz, api, entry):
    api[0].side_effect = MyHomeConnectionError("x")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_auth_failure_starts_reauth(hass, tz, api, entry):
    api[0].side_effect = MyHomeAuthError("x")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_options_change_reloads_with_new_window(hass, loaded):
    hass.config_entries.async_update_entry(loaded, options={CONF_DAYS_AHEAD: 8})
    await hass.async_block_till_done()
    assert [i["uid"] for i in await get_items(hass)] == ["c1@2026-12-11#0", "c8@2026-12-17#0"]


async def test_unload(hass, loaded):
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert loaded.state is ConfigEntryState.NOT_LOADED


DOC_SAME_DATE = {**DOC_DUE, "completions": [{"id": "k1", "choreId": "c1"}]}
STALE = TodoItem(uid="c1@2026-12-11#0", summary="Vacuum", status=TodoItemStatus.COMPLETED)


async def test_same_date_reschedule_duplicate_completes_once(hass, loaded, api):
    get_chores, complete = api
    get_chores.return_value = DOC_SAME_DATE
    ent = entity(hass)
    await ent.async_update_todo_item(STALE)
    await ent.async_update_todo_item(STALE)
    complete.assert_awaited_once_with("h1", "c1")
    assert [i.uid for i in ent.todo_items] == ["c1@2026-12-11#1"]


async def test_refresh_failure_after_complete_blocks_duplicate(hass, loaded, api):
    get_chores, complete = api
    get_chores.side_effect = MyHomeConnectionError("x")
    ent = entity(hass)
    await ent.async_update_todo_item(STALE)
    await ent.async_update_todo_item(STALE)
    complete.assert_awaited_once_with("h1", "c1")
    assert "c1@2026-12-11#0" not in [i.uid for i in ent.todo_items]


async def test_unreachable_on_complete_refreshes_before_error(hass, loaded, api):
    get_chores, complete = api
    complete.side_effect = MyHomeConnectionError("x")
    get_chores.return_value = DOC_SAME_DATE  # the POST actually landed
    with pytest.raises(HomeAssistantError, match="^My Home unreachable$"):
        await entity(hass).async_update_todo_item(STALE)
    assert get_chores.await_count == 2
    await entity(hass).async_update_todo_item(STALE)  # retry of the stale uid
    complete.assert_awaited_once()


async def test_unreachable_complete_and_refresh_blocks_retry_until_refresh(hass, loaded, api):
    get_chores, complete = api
    complete.side_effect = MyHomeConnectionError("x")
    get_chores.side_effect = MyHomeConnectionError("x")  # the follow-up refresh fails too
    ent = entity(hass)
    with pytest.raises(HomeAssistantError, match="^My Home unreachable$"):
        await ent.async_update_todo_item(STALE)
    assert "c1@2026-12-11#0" not in [i.uid for i in ent.todo_items]
    await ent.async_update_todo_item(STALE)  # outcome unknown: the retry is refused
    complete.assert_awaited_once()

    # A successful refresh confirms the POST never landed: the item is back.
    get_chores.side_effect = None
    get_chores.return_value = DOC_DUE
    await ent.coordinator.async_refresh()
    assert [i.uid for i in ent.todo_items] == ["c1@2026-12-11#0"]
    complete.side_effect = None
    await ent.async_update_todo_item(STALE)
    assert complete.await_count == 2
