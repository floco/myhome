# HA Chores To-do Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A HACS-installable Home Assistant custom integration that exposes the myhome chores due within N days (default 7, overdue included) as one to-do list. Ticking an item completes the chore in myhome.

**Architecture:** `custom_components/myhome/` at the repo root. A thin aiohttp client (`api.py`) calls myhome's existing REST API with a Bearer API token. A pure function (`items.py`) turns the chores document into `TodoItem`s. A `DataUpdateCoordinator` polls every 5 minutes. A `TodoListEntity` handles completion with a per-chore lock and due-date-stamped uids. No myhome backend changes.

**Tech Stack:** Home Assistant custom integration (Python 3.13), `pytest-homeassistant-custom-component` (pinned `0.13.316`, which bundles HA 2026.2.3), GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-09-ha-chores-todo-design.md`

## Global Constraints

- Domain `myhome`. `iot_class: local_polling`, `integration_type: service`, `config_flow: true`, no `requirements` (use `homeassistant.helpers.aiohttp_client.async_get_clientsession`).
- Minimum HA version: `2024.12.0` (needed for `_get_reauth_entry`, `async_update_reload_and_abort(data_updates=)`, `OptionsFlow` without passing `config_entry`, `DataUpdateCoordinator(config_entry=)`). Use the same value in `hacs.json`.
- `manifest.json` `version` must equal `addon/config.yaml` `version` (currently `0.41.1`). The release workflow enforces this from Task 5 onward.
- Poll interval 5 minutes. HTTP timeout 10 s.
- Days ahead: default `7`, range `0`–`60`, set in the options flow.
- Probe chore id: `__probe__`.
- Error copy (EN, verbatim from the spec):
  - read-only token: "This token is read-only. Create one with the Normal role."
  - un-check / edit: "Only completing chores is supported from Home Assistant"
  - auth on complete: "Token lacks permission or is invalid"
  - connection: "My Home unreachable"
  - 404 on complete: "Chore no longer exists"
- UI text in EN + FR (`strings.json`, `translations/en.json`, `translations/fr.json`).
- HA tests live in `tests_ha/` with their own `tests_ha/requirements.txt`. They are never added to the backend's dependencies.

## Review Focus

1. **myhome returns a chore whose `nextDueDate` is `""` or not ISO, or an assignment with `nextDueDate: ""`.** That chore falls back or is excluded, and the list never crashes. → `test_items.py::test_unparseable_and_empty_dates`
2. **The user pastes an ingress URL, or a URL that serves HTML** (HA login page, a reverse proxy error page, status 200 with a non-JSON body). The flow shows "cannot connect", not an unhandled exception. → `test_api.py::test_non_json_body_is_connection_error`
3. **The first poll fails because myhome is down when HA boots.** Setup is retried (`ConfigEntryNotReady`) and the entity doesn't crash. → `test_todo.py::test_setup_retries_when_unreachable`
4. **A chore is deleted in myhome between a poll and a tick.** The user sees "Chore no longer exists" and the list refreshes. → `test_todo.py::test_complete_deleted_chore`
5. **Days ahead set to 0.** Only overdue chores and chores due today show. → `test_items.py::test_window_zero_days`

---

## File structure

| Path | Responsibility |
|---|---|
| `hacs.json` | HACS metadata |
| `custom_components/myhome/manifest.json` | Integration manifest |
| `custom_components/myhome/const.py` | Constants |
| `custom_components/myhome/api.py` | REST client + typed errors |
| `custom_components/myhome/items.py` | Pure chores-doc → `TodoItem` mapping (no `hass`) |
| `custom_components/myhome/config_flow.py` | Config, reauth and options flows |
| `custom_components/myhome/coordinator.py` | Polling coordinator |
| `custom_components/myhome/__init__.py` | Entry setup/unload, update listener |
| `custom_components/myhome/todo.py` | `TodoListEntity` |
| `custom_components/myhome/strings.json`, `translations/{en,fr}.json` | UI text |
| `tests_ha/requirements.txt`, `tests_ha/pytest.ini`, `tests_ha/conftest.py` | HA test harness |
| `tests_ha/test_{api,items,config_flow,todo}.py` | Tests |
| `.github/workflows/ci.yml` | New `ha-integration` job |
| `.github/workflows/release.yml` | Manifest-version check |
| `README.md` | Install/setup section |

---

### Task 1: Scaffolding, test harness, API client

**Files:**
- Create: `hacs.json`, `custom_components/myhome/{manifest.json,const.py,api.py,__init__.py}` (`__init__.py` only has a docstring for now), `tests_ha/{requirements.txt,pytest.ini,conftest.py,test_api.py}`
- Modify: `.github/workflows/ci.yml` (add job)

**Interfaces:**
- Produces (`const.py`): `DOMAIN = "myhome"`, `CONF_HOME_ID = "home_id"`, `CONF_DAYS_AHEAD = "days_ahead"`, `DEFAULT_DAYS_AHEAD = 7`, `MAX_DAYS_AHEAD = 60`, `SCAN_INTERVAL = timedelta(minutes=5)`, `PROBE_CHORE_ID = "__probe__"`, `REQUEST_TIMEOUT = 10`. Use HA's `CONF_URL`, `CONF_API_TOKEN` and `CONF_VERIFY_SSL` from `homeassistant.const`.
- Produces (`api.py`):
  - `class MyHomeError(Exception)`, with subclasses `MyHomeAuthError`, `MyHomeConnectionError`, `MyHomeNotFoundError`
  - `class MyHomeApi:`
    - `__init__(self, session: aiohttp.ClientSession, url: str, token: str)`. Strips trailing `/` from `url`.
    - `async get_homes() -> list[dict]` (GET `/api/homes`)
    - `async get_chores(home_id: str) -> dict` (GET `/api/homes/{home_id}/chores`)
    - `async complete_chore(home_id: str, chore_id: str) -> dict` (POST `…/chores/{chore_id}/complete`, JSON `{}`)
    - `async can_write(home_id: str) -> bool` (POST `…/chores/__probe__/complete`, `{}`). 404 → `True`, 403 → `False`, 401 → `MyHomeAuthError`, anything else → `MyHomeConnectionError`.
  - Error mapping for the other methods: 401/403 → `MyHomeAuthError`; 404 → `MyHomeNotFoundError`; any other status ≥ 400, `aiohttp.ClientError`, `TimeoutError`, or a body that isn't JSON (including `ContentTypeError`) → `MyHomeConnectionError`. Send header `Authorization: Bearer <token>` on every request.

- [ ] **Step 1: Harness.**
  - `tests_ha/requirements.txt`: `pytest-homeassistant-custom-component==0.13.316`.
  - `tests_ha/pytest.ini`: `[pytest]`, `asyncio_mode = auto`, `testpaths = .`.
  - `tests_ha/conftest.py`: insert the repo root at `sys.path[0]`, plus an autouse fixture `auto_enable_custom_integrations(enable_custom_integrations)` that yields.
  - `manifest.json` fields: `domain`, `name: "My Home"`, `version: "0.41.1"`, `documentation: "https://github.com/floco/myhome"`, `issue_tracker: "https://github.com/floco/myhome/issues"`, `codeowners: ["@floco"]`, plus the Global Constraints fields.
  - `hacs.json`: `{"name": "My Home", "homeassistant": "2024.12.0", "render_readme": false}`.
  - Local venv:
    ```bash
    uv venv -p 3.13 .venv-ha && VIRTUAL_ENV=.venv-ha uv pip install -r tests_ha/requirements.txt
    ```
    Add `.venv-ha/` to `.gitignore`.

- [ ] **Step 2: Write failing `tests_ha/test_api.py`** using `aioclient_mock` and `async_get_clientsession(hass)`:
  - `test_get_homes_sends_bearer` (URL given as `"http://myhome:8000/"`): GET `http://myhome:8000/api/homes` returns `[{"id":"h1","name":"Home"}]`. Assert the result and that the request carried `Authorization: Bearer tok`.
  - `test_get_chores_401_is_auth_error`, `test_get_chores_403_is_auth_error`
  - `test_complete_chore_posts_and_returns` (asserts method POST, URL, returned dict)
  - `test_complete_chore_404_is_not_found`
  - `test_500_is_connection_error`, `test_client_error_is_connection_error` (`exc=aiohttp.ClientError()`), `test_timeout_is_connection_error` (`exc=TimeoutError()`)
  - `test_non_json_body_is_connection_error` (200 with `text="<html>login</html>"`, content-type `text/html`)
  - `test_can_write_404_true`, `test_can_write_403_false`, `test_can_write_401_raises_auth`. Assert the probe URL ends with `/chores/__probe__/complete`.

- [ ] **Step 3: Run it to confirm it fails**
  - Run: `.venv-ha/bin/pytest -c tests_ha/pytest.ini tests_ha/test_api.py -q`
  - Expected: FAIL (import error).

- [ ] **Step 4: Implement `const.py` and `api.py`** as specified in Interfaces. Use one private `_request(method, path, *, json=None) -> Any` helper (returns the parsed JSON body) wrapped in `asyncio.timeout(REQUEST_TIMEOUT)`. `can_write` inspects the status before generic mapping.

- [ ] **Step 5: Run the tests**
  - Same command. Expected: all pass.

- [ ] **Step 6: CI job.** In `ci.yml`, add job `ha-integration`:
  - checkout
  - `actions/setup-python@v6` with `python-version: '3.13'`
  - `pip install -r tests_ha/requirements.txt`
  - `pytest -c tests_ha/pytest.ini tests_ha`

- [ ] **Step 7: Commit**
  - `git add hacs.json custom_components tests_ha .github/workflows/ci.yml .gitignore`
  - Message: `feat(ha): scaffold myhome integration + REST client`

---

### Task 2: Chores → to-do items mapping

**Files:**
- Create: `custom_components/myhome/items.py`, `tests_ha/test_items.py`

**Interfaces:**
- Consumes: nothing from Task 1 except the package.
- Produces (`items.py`):
  - `effective_due(chore: dict, assignments: list[dict]) -> datetime | None`. Earliest parseable non-empty `nextDueDate` among this chore's assignments (`a["choreId"] == chore["id"]`), else the chore's own parseable `nextDueDate`, else `None`. Parse with `datetime.fromisoformat(s.replace("Z", "+00:00"))`; naive results are treated as UTC.
  - `make_uid(chore_id: str, due: date) -> str` → `f"{chore_id}@{due.isoformat()}"`
  - `chore_id_from_uid(uid: str) -> str` → the part before the last `@`
  - `build_items(doc: dict | None, now: datetime, days_ahead: int) -> list[TodoItem]`. `now` is tz-aware in HA's zone, and each due date becomes `due_dt.astimezone(now.tzinfo).date()`. Include an item when `due_date <= now.date() + timedelta(days=days_ahead)`. Sort by `(due_date, name.casefold())`. `doc is None` → `[]`.
    - `uid`: `make_uid(id, due_date)`
    - `summary`: `f"{emoji} {name}"`, or `name` when `emoji` is empty or whitespace
    - `status`: `TodoItemStatus.NEEDS_ACTION`
    - `due`: `due_date` (a `date`, not a `datetime`)
    - `description`: `description.strip()[:200]` or `None` when empty

- [ ] **Step 1: Write failing tests** with a fixed `now = datetime(2026, 12, 9, 10, 0, tzinfo=ZoneInfo("Europe/Brussels"))`:
  - `test_includes_overdue_and_within_window`: dues `2026-12-01T00:00:00Z` (overdue), `2026-12-16T00:00:00Z` (day 7), and `2026-12-17T00:00:00Z` (day 8), with `days_ahead=7`. The first two are included, the third is not.
  - `test_window_zero_days`: `2026-12-09T20:00:00Z` included, `2026-12-10T00:00:00Z` excluded, overdue included.
  - `test_assignment_earliest_due_wins`: chore due `2026-12-30Z`, assignments `2026-12-20Z` and `2026-12-11Z`. `due == date(2026,12,11)`, included.
  - `test_assignment_empty_due_falls_back_to_chore`: assignment `nextDueDate: ""`. The chore's date is used.
  - `test_unparseable_and_empty_dates`: chore `nextDueDate: "garbage"` with no assignments is excluded and nothing raises. Chore `nextDueDate: ""` with one assignment `"2026-12-10T00:00:00Z"` is included.
  - `test_timezone_conversion`: `2026-12-09T23:30:00Z` gives `due == date(2026,12,10)` in Brussels.
  - `test_summary_uid_description`: emoji/no-emoji summaries, `uid == "c1@2026-12-11"`, description truncated to 200, empty description gives `None`.
  - `test_sorted_by_due_then_name`
  - `test_uid_roundtrip`: `chore_id_from_uid(make_uid("a@b", date(2026,1,2))) == "a@b"`
  - `test_none_doc_is_empty`

- [ ] **Step 2: Run** `.venv-ha/bin/pytest -c tests_ha/pytest.ini tests_ha/test_items.py -q`. Expected: FAIL (import error).

- [ ] **Step 3: Implement `items.py`** per Interfaces.

- [ ] **Step 4: Run the tests.** Expected: pass.

- [ ] **Step 5: Commit** with message `feat(ha): map chores to due-soon to-do items`.

---

### Task 3: Config flow, reauth, options

**Files:**
- Create: `custom_components/myhome/{config_flow.py,strings.json,translations/en.json,translations/fr.json}`, `tests_ha/test_config_flow.py`

**Interfaces:**
- Consumes: `MyHomeApi`, the errors and the constants from Task 1.
- Produces:
  - Entry `data`: `{CONF_URL, CONF_API_TOKEN, CONF_VERIFY_SSL, CONF_HOME_ID}`
  - Entry `options`: `{CONF_DAYS_AHEAD}` (absent = default)
  - `title`: the home name
  - `unique_id`: `home_id`
  - Class `MyHomeConfigFlow(ConfigFlow, domain=DOMAIN)`, `VERSION = 1`, and class `MyHomeOptionsFlow(OptionsFlow)`

**Flow behaviour:**
- **Step `user`** (fields: `url` str, `api_token` str, `verify_ssl` bool default `True`):
  - Build the API with `async_get_clientsession(self.hass, verify_ssl=…)` and call `get_homes()`.
  - Errors: `MyHomeAuthError` → `invalid_auth`. `MyHomeConnectionError` → `cannot_connect`. An empty list → abort `no_homes`.
  - If there is one home, go straight to `_finish(home)`. If there are several, go to step `home` (field `home_id` as a `vol.In({id: name})` select).
- **`_finish(home)`**:
  - `await self.async_set_unique_id(home_id)` and `self._abort_if_unique_id_configured()`.
  - `can_write(home_id)`: `False` → error `read_only` on the current step's form. Auth/connection errors map as in `user`.
  - Otherwise `async_create_entry(title=home["name"], data=…)`.
- **Reauth** (`async_step_reauth` → `reauth_confirm`, field `api_token`):
  - Using the stored URL, verify_ssl and home_id, run `get_homes()` then `can_write(home_id)`.
  - Errors are the same as above.
  - On success: `async_update_reload_and_abort(self._get_reauth_entry(), data_updates={CONF_API_TOKEN: token})`.
- **Options**: field `days_ahead`, `vol.All(vol.Coerce(int), vol.Range(min=0, max=60))`, default = current option or 7. Saving creates the entry (the reload is done by the update listener in Task 4).
- **Strings**: step titles/descriptions plus errors `invalid_auth` ("Invalid API token"), `cannot_connect` ("Cannot connect to My Home. Use the add-on's internal address (http://<add-on hostname>:8000) or a mapped port, not the ingress URL."), `read_only` (verbatim from Global Constraints). Aborts: `already_configured`, `no_homes` ("No homes found in My Home"), `reauth_successful`. The `url` field description mentions `http://<add-on hostname>:8000` (hostname from the add-on's Info page). `fr.json` gets French translations of all of it. `strings.json` and `en.json` are identical.

- [ ] **Step 1: Write failing `tests_ha/test_config_flow.py`**. Patch `custom_components.myhome.config_flow.MyHomeApi` methods with `AsyncMock`, and patch `custom_components.myhome.async_setup_entry` to return `True`:
  - `test_single_home_creates_entry`: data includes the url with the trailing slash stripped, the token, `verify_ssl` and `home_id`. Title is the home name. `unique_id == "h1"`.
  - `test_multiple_homes_shows_picker_then_creates`
  - `test_invalid_auth`, `test_cannot_connect`: the form shows again with the error.
  - `test_no_homes_aborts`
  - `test_read_only_token_rejected`: `can_write=False` gives error `read_only`.
  - `test_duplicate_home_aborts`: an existing `MockConfigEntry(unique_id="h1")` gives abort `already_configured`.
  - `test_reauth_updates_token`: abort `reauth_successful`, and the entry data has the new token.
  - `test_reauth_read_only_rejected`
  - `test_options_days_ahead`: setting 14 gives `options == {"days_ahead": 14}`, and 61 is rejected (`InvalidData`).

- [ ] **Step 2: Run** `.venv-ha/bin/pytest -c tests_ha/pytest.ini tests_ha/test_config_flow.py -q`. Expected: FAIL.

- [ ] **Step 3: Implement** `config_flow.py`, `strings.json` and the translations as specified. Wire the options flow via `async_get_options_flow` returning `MyHomeOptionsFlow()`.

- [ ] **Step 4: Run the tests.** Expected: pass.

- [ ] **Step 5: Commit** with message `feat(ha): config flow with home picker, write probe, reauth, options`.

---

### Task 4: Coordinator, setup, to-do entity with completion

**Files:**
- Create: `custom_components/myhome/{coordinator.py,todo.py}`, `tests_ha/test_todo.py`
- Modify: `custom_components/myhome/__init__.py`

**Interfaces:**
- Consumes: `MyHomeApi` and errors (Task 1); `build_items` and `chore_id_from_uid` (Task 2); entry data and options (Task 3).
- Produces:
  - `coordinator.py`: `class MyHomeCoordinator(DataUpdateCoordinator[dict])`, with `__init__(self, hass, entry: ConfigEntry, api: MyHomeApi)` (passes `config_entry=entry`, `update_interval=SCAN_INTERVAL`), and attributes `.api` and `.home_id`. `_async_update_data` returns `api.get_chores(home_id)`, mapping `MyHomeAuthError` → `ConfigEntryAuthFailed` and `MyHomeConnectionError` → `UpdateFailed`.
  - `__init__.py`: `type MyHomeConfigEntry = ConfigEntry[MyHomeCoordinator]`, plus `async_setup_entry`, `async_unload_entry` and an update listener that reloads the entry on options change.
    - Setup builds the session with `verify_ssl` from data, creates the coordinator, calls `async_config_entry_first_refresh()` (this raises `ConfigEntryNotReady` or `ConfigEntryAuthFailed` by itself), stores it in `entry.runtime_data`, and forwards `[Platform.TODO]`.
  - `todo.py`: `class MyHomeChoresTodo(CoordinatorEntity[MyHomeCoordinator], TodoListEntity)`
    - `_attr_has_entity_name = True`, `_attr_translation_key = "chores"` (name "Chores" / "Tâches")
    - `unique_id = f"{home_id}_chores"`
    - `device_info = DeviceInfo(identifiers={(DOMAIN, home_id)}, name=entry.title, manufacturer="My Home", entry_type=DeviceEntryType.SERVICE)`. This gives `todo.<home>_chores`.
    - `_attr_supported_features = TodoListEntityFeature.UPDATE_TODO_ITEM`
    - `todo_items` property: `build_items(self.coordinator.data, dt_util.now(), entry.options.get(CONF_DAYS_AHEAD, DEFAULT_DAYS_AHEAD))`

**`async_update_todo_item(item)` behaviour (spec: "Completing an item"):**
1. If `item.status != TodoItemStatus.COMPLETED`, raise `HomeAssistantError("Only completing chores is supported from Home Assistant")`.
2. Set `chore_id = chore_id_from_uid(item.uid)`. Then, inside `async with self._locks.setdefault(chore_id, asyncio.Lock())`:
   1. If `item.uid` isn't among the uids of the current `todo_items`, log at debug level and return without calling the API.
   2. Call `api.complete_chore`. Error handling:
      - `MyHomeAuthError` → `self.coordinator.config_entry.async_start_reauth(self.hass)`, then raise `HomeAssistantError("Token lacks permission or is invalid")`.
      - `MyHomeNotFoundError` → `await self.coordinator.async_refresh()`, then raise `HomeAssistantError("Chore no longer exists")`.
      - `MyHomeConnectionError` → raise `HomeAssistantError("My Home unreachable")`.
   3. On success, `await self.coordinator.async_refresh()`. Use the immediate refresh, not `async_request_refresh`: the refresh must land inside the lock so that a concurrent duplicate sees the new uid.

- [ ] **Step 1: Write failing `tests_ha/test_todo.py`**:
  - **Setup:** a fixture sets up a `MockConfigEntry` (data from Task 3, `unique_id="h1"`, title "Home") with `MyHomeApi.get_chores` / `complete_chore` patched as `AsyncMock`, and freezes time to 2026-12-09 10:00 Europe/Brussels via `freezer` with `hass.config.set_time_zone`. Call `todo.get_items` with `return_response=True`.
  - `test_entity_lists_due_soon_items`: `todo.home_chores` exists, returns the expected summaries/uids/due dates, and excludes the day-8 chore. State = count of items.
  - `test_complete_calls_api_and_refreshes`:
    - `get_chores` side effect: `[doc_due, doc_rescheduled]`.
    - Service `todo.update_item` with `item="c1@2026-12-11"`, `status="completed"`.
    - Assert `complete_chore` was awaited once with `("h1","c1")` and `get_chores` was awaited twice. The item is gone from `todo.get_items`.
  - `test_uncheck_rejected`: `status="needs_action"` raises `HomeAssistantError` with the exact copy, and `complete_chore` is not awaited.
  - `test_concurrent_duplicate_completes_once`: call the entity's `async_update_todo_item` twice via `asyncio.gather` with the same completed item. `complete_chore` is awaited once.
  - `test_complete_auth_error_starts_reauth`: `HomeAssistantError` with the exact copy, and `hass.config_entries.flow.async_progress()` has a `reauth` flow.
  - `test_complete_deleted_chore`: the 404 gives the exact copy and `get_chores` is awaited again.
  - `test_complete_unreachable`: exact copy.
  - `test_setup_retries_when_unreachable`: `get_chores` raises `MyHomeConnectionError`, and the entry state is `SETUP_RETRY`.
  - `test_setup_auth_failure_starts_reauth`: entry state `SETUP_ERROR`, and a reauth flow is in progress.
  - `test_options_change_reloads_with_new_window`: update options to `days_ahead=8`, then `await hass.async_block_till_done()`. The day-8 chore now appears.
  - `test_unload`: `async_unload` returns `True`.

- [ ] **Step 2: Run** `.venv-ha/bin/pytest -c tests_ha/pytest.ini tests_ha/test_todo.py -q`. Expected: FAIL.

- [ ] **Step 3: Implement** `coordinator.py`, `__init__.py` and `todo.py` per Interfaces. Add `"entity": {"todo": {"chores": {"name": "Chores"}}}` to `strings.json`/`en.json`, and `"Tâches"` in `fr.json`.

- [ ] **Step 4: Run the full HA suite:** `.venv-ha/bin/pytest -c tests_ha/pytest.ini tests_ha -q`. Expected: all pass.

- [ ] **Step 5: Commit** with message `feat(ha): chores to-do entity with safe completion`.

---

### Task 5: Release check and docs

**Files:**
- Modify: `.github/workflows/release.yml`, `README.md`

- [ ] **Step 1: Release check.** Add a step after "Validate tag matches addon/config.yaml version":
  - Read `custom_components/myhome/manifest.json` `version` with `python3 -c 'import json;print(json.load(open("custom_components/myhome/manifest.json"))["version"])'`.
  - Fail with `ERROR: manifest.json version X does not match tag` if it differs from `${GITHUB_REF_NAME#v}`.

- [ ] **Step 2: README.** Add a section `## Home Assistant chores to-do list` after the add-on "Configuration" section, covering:
  1. Installing via HACS: Custom repositories → `https://github.com/floco/myhome`, category Integration, then restart HA.
  2. Creating an API token with the **Normal** role in My Home → Settings → API Tokens. Read-only tokens are rejected.
  3. Adding the integration: Settings → Devices & services → Add → My Home. URL `http://<add-on hostname>:8000` (Info page of the add-on), or `http://<LAN IP>:8000` if the port is mapped. Never the ingress URL.
  4. Options: "Days ahead" (default 7).
  5. Behaviour: one item per chore, overdue included, ticking completes all rooms, refreshes every 5 minutes, no add/edit/un-check.

- [ ] **Step 3: Verify the YAML still parses:** `python3 -c 'import yaml;yaml.safe_load(open(".github/workflows/release.yml"))'`. Expected: no output. Also re-run the full HA suite and `pytest packages/backend -q` to confirm the backend is untouched. Expected: all pass.

- [ ] **Step 4: Commit** with message `docs(ha): README setup + release manifest-version check`.

---

### Task 6: Live smoke test (manual, against a real myhome)

- [ ] **Step 1:** Start an isolated myhome instance (see the memory recipe "Demo home status" for the isolated-instance setup) with a demo home, and create a Normal-role API token through the API.
- [ ] **Step 2:** In `.venv-ha`, run `hass -c <scratch config dir>` with `custom_components` symlinked into it. Add the integration through the UI (or the config-flow REST API) using the real URL and token.
- [ ] **Step 3:** Check:
  - `todo.<home>_chores` lists the expected due-soon chores.
  - Calling `todo.update_item` completes the chore in myhome, which shows a new completion and a new due date in `GET /chores`.
  - A read-only token is rejected in the flow.
- [ ] **Step 4:** Report the results. If any bug is found, add a failing test to the owning task's test file, fix it, and commit.
