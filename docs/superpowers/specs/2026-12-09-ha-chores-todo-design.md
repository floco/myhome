# Home Assistant Chores To-do Integration — Design

**Date:** 2026-12-09
**Status:** Approved

## Intent

Show myhome chores that are due soon as a to-do list in Home Assistant, mainly on a dashboard (the built-in to-do card). Ticking an item off in HA completes the chore in myhome, and myhome reschedules it exactly as if it had been completed in the app. This follows the pattern of Donetick's HA integration.

## Decisions (made by the user)

- **One list.** It holds chores that are overdue or due within the next 7 days.
- **Approach A.** A custom HA integration, installable through HACS, hosted in this repo.
- **One item per chore**, not one per room assignment. This mirrors myhome's Chores page. Ticking an item completes the whole chore (all its rooms), the same as the main complete action in the app.

## Goals

- A `todo.<home>_chores` entity listing the chores that are overdue or due within the window.
- Two-way completion: checking an item in HA completes it in myhome, and the list refreshes right away.
- Changes made in myhome (new chores, completions, edits) show up in HA within a few minutes.
- Setup happens through the HA UI (a config flow), with no YAML.

## Non-goals

- Creating, renaming, deleting or re-dating chores from HA.
- Per-room items, skip, notes, or backdated completion from HA.
- Sensors (overdue count and so on), calendar entities, or notifications. These could be added later.
- The add-on auto-installing the integration or using Supervisor discovery (approach B). This could be added on top later.
- Any change to the myhome backend. The existing REST API is enough.

## Anti-goals

- Completing the wrong chore, or completing a chore twice because of a double event or a retry.
- Silently swallowing failures. If myhome rejects a completion (bad token, read-only token, unreachable), the user must see an error in HA, and the item must not appear done.
- HA showing an item as done while myhome still has it due.

## Approaches considered

| | Approach | Trade-off | Verdict |
|---|---|---|---|
| A | Custom integration (`custom_components/myhome`) in this repo, installed via HACS, polling myhome's REST API with an API token | The standard HA pattern (the same as Donetick). One-time HACS install plus pasting a token | **Chosen** |
| B | Same integration, but the add-on copies it into `/config/custom_components` and uses Supervisor discovery | The smoothest setup, but an add-on writing into HA's config folder is fragile, still needs an HA restart, and doesn't help people running myhome outside the add-on | Possible later addition on top of A |
| C | The add-on pushes chores into HA's built-in Local To-do and watches its events | Two copies of the data that drift apart, no stable link back to chores, HA-side edits are lost | Rejected |

## Existing myhome surface used (no changes needed)

- **Auth.** Opaque API tokens sent as `Authorization: Bearer <token>`, created by the user in Settings → API Tokens. A token's role must be at least `normal` to complete chores. A `ro` token can read but gets 403 on complete.
- `GET /api/homes` returns `[{id, name, type, enabledModules, createdAt}]`.
- `GET /api/homes/{home_id}/chores` returns `{chores, assignments, completions}`:
  - `Chore`: `id, name, emoji, nextDueDate (ISO 8601 UTC, "…Z"), description, frequencyType, …`
  - `Assignment`: `id, choreId, roomId, nextDueDate ("" = unset), label`
- `POST /api/homes/{home_id}/chores/{chore_id}/complete` with body `{}` completes the chore and all its assignments, recomputes `nextDueDate`, and returns the updated `Chore`.
- The add-on's port 8000 is **not published by default** (`ports: 8000/tcp: null`). HA Core can still reach the add-on on the internal Supervisor network at `http://<add-on hostname>:8000` (the hostname is shown on the add-on's Info page, e.g. `xxxxxxxx-myhome`). Users who mapped port 8000 can use the LAN address instead (e.g. `http://192.168.3.229:8000`). Ingress URLs do not work: they need a browser session.
- `ro` tokens pass every GET but get 403 on POST from the auth middleware. The API can't report a token's role (`/api/auth/me` returns the owner's role), but a POST to `/api/homes/{id}/chores/__probe__/complete` returns 403 for `ro` and 404 for `normal`/`admin`, without changing anything.

## Design

### Placement and packaging

- `custom_components/myhome/` at the repo root, next to the existing `addon/` and `repository.yaml`.
- A root `hacs.json` (`name: "My Home"`, `homeassistant` minimum version) so the repo can be added to HACS as a custom "Integration" repository. The add-on repository mechanism (`repository.yaml`) is unaffected.
- `manifest.json`: domain `myhome`, `config_flow: true`, `iot_class: local_polling`, `integration_type: service`, no extra requirements (it uses HA's shared aiohttp client session). Its `version` is bumped with each myhome release, alongside `addon/config.yaml`.

### Files

| File | Purpose |
|---|---|
| `__init__.py` | Set up / unload the config entry, create the API client and coordinator, forward to the `todo` platform |
| `api.py` | Thin async client: `get_homes()`, `get_chores(home_id)`, `complete_chore(home_id, chore_id)`; maps 401/403 to an auth error and network/5xx errors to a connection error |
| `config_flow.py` | Config flow (URL → token → validate → pick home) plus an options flow (window days) |
| `coordinator.py` | `DataUpdateCoordinator` that polls the chores document every 5 minutes |
| `todo.py` | The `TodoListEntity` |
| `const.py`, `strings.json`, `translations/en.json`, `translations/fr.json` | Constants and UI text (myhome ships EN + FR) |

### Config flow

1. The user enters the **URL** (trailing slash stripped). The field description and README recommend the internal add-on hostname (`http://<add-on hostname>:8000`), with a mapped LAN port as the alternative *(builder-check call: no change to the add-on's port defaults)*, the **API token**, and a **verify SSL** toggle (default on).
2. The flow calls `GET /api/homes`. A 401 gives the error "invalid token", and unreachable or non-JSON gives "cannot connect".
3. **Write-permission probe:** POST `/api/homes/{home_id}/chores/__probe__/complete` with `{}` (run after the home is picked). A 404 means the token can complete chores. A 403 gives the error "This token is read-only. Create one with the Normal role." *(Builder-check call: reject `ro` tokens up front instead of failing on the first tick.)*
3a. If there is exactly one home, it's picked automatically. Otherwise the user picks one from a dropdown of home names.
4. The entry is titled with the home name. The unique ID is `<home_id>`, so the same home can't be added twice. One config entry gives one home and one to-do entity. Several homes means adding the integration several times.
5. **Options flow:** "Days ahead" (integer, default 7, range 0–60). Changing it reloads the entry.
6. **Reauth flow:** triggered by a 401/403 on polling, or a 401/403 on completion (the token was revoked or downgraded). It asks for a new token and runs the same validation and write probe.

### Which chores appear

For each chore, the **effective due date** is the earliest non-empty `nextDueDate` among its assignments, falling back to the chore's own `nextDueDate` when it has no assignments or all are unset. A chore with no parseable due date is left out. *(In the API, completion looks a chore up by `chore_id`, the part of the uid before `@`.)*

Dates are converted to HA's configured time zone before taking the calendar date. This matches how the myhome app displays due dates (the browser's local time). *(Builder-check call: hand-set dates are stored as UTC midnight, so zones behind UTC would show them a day early. That's the same as the app today and doesn't affect European installs. Fixing it belongs in myhome itself, not here.)*

A chore is shown when its effective due date is on or before the end of the day `today + days_ahead`, in HA's time zone. Overdue chores are always included. Items are sorted by effective due date, then by name.

### To-do item mapping

| HA field | Value |
|---|---|
| `uid` | `"{chore_id}@{effective due date, ISO date}"`, so the uid changes once a chore is rescheduled (see the double-completion guard) |
| `summary` | `"{emoji} {name}"` (just the name if there's no emoji) |
| `status` | always `needs_action`; completed chores leave the list (see below) |
| `due` | effective due date as a `date` (in HA's time zone). myhome due dates carry no meaningful time of day, so a date avoids odd "due at 01:00" displays |
| `description` | room names aren't available from the chores API, so the chore's `description` (first ~200 chars), or empty |

Supported features: `UPDATE_TODO_ITEM` only. There is no create, delete, move or due-date editing.

### Completing an item

`async_update_todo_item(item)`:
- If `item.status == completed`, call `complete_chore(home_id, item.uid)`, then `await coordinator.async_request_refresh()`. After the refresh the chore either drops out of the list (next due date past the window) or reappears unchecked with its new due date (e.g. a daily chore). That is the correct state, since myhome now has a new occurrence due.
- If the update is anything else (an un-check, or a summary edit from the HA UI), raise `HomeAssistantError("Only completing chores is supported from Home Assistant")`, so HA shows an error and keeps the current state.
- If the complete call fails, raise `HomeAssistantError` with the reason (401/403 → "token lacks permission or is invalid", and also start reauth; connection → "My Home unreachable"; 404 → "chore no longer exists", followed by a refresh). The item is not marked done, because the entity state comes from the coordinator and is never set optimistically.
- **Double-completion guard** *(builder-check call)*. The backend `complete` endpoint is not idempotent: a duplicate call records a second completion and, for `scheduleFromDue` chores, skips an occurrence. So:
  - The uid encodes the due date shown. Once a completion reschedules the chore, the old uid no longer exists, and a late duplicate (double tap, second dashboard, automation) refers to an unknown uid. It's ignored (debug log, no API call).
  - A per-chore `asyncio.Lock` covers the check → complete → refresh sequence, so two concurrent updates for the same uid can't both pass the check before the first refresh lands.
  - Completing the same chore twice from HA is therefore only possible if the user ticks the *new* occurrence, which is intended.

### Polling and errors

- The coordinator polls `GET /chores` every 5 minutes.
- Connection errors raise `UpdateFailed`, so the entity becomes unavailable until myhome is back.
- Auth errors raise `ConfigEntryAuthFailed`, which triggers reauth.

### Testing

- Use `pytest-homeassistant-custom-component` in its own test directory (`custom_components/myhome/tests/` or `tests_ha/`) with its own requirements file, kept separate from the backend's dependencies.
- Add a dedicated CI job (it's heavy, so it shouldn't slow the existing backend/frontend jobs).
- Cover:
  - the config flow (happy path, invalid token, cannot connect, single vs multiple homes, duplicate home aborts, options, reauth)
  - item filtering and effective-due-date logic (assignments vs chore date, overdue, window edge at end of day, time zone, unparseable dates)
  - completion (calls the right endpoint, refreshes, error mapping, rejected un-check, stale-uid ignored, concurrent duplicate only calls the API once, 403 starts reauth)
  - write probe (404 → ok, 403 → read-only error)
- Mock the HTTP API with `aioclient_mock`.

### Docs

- A README section explaining how to install through HACS (custom repository URL, category Integration), create an API token with the `normal` role in myhome Settings, and which URL to use (the add-on's port 8000, not the ingress URL).
- A CHANGELOG entry for the release that ships this.

## Left to the builder

- Exact minimum HA version in `hacs.json`/`manifest.json`. Pick the lowest version that has the to-do platform features used, at least 2024.x.
- Whether `description` also includes the frequency (e.g. "every 2 weeks"). Nice to have, optional.
- Icons/branding for HACS (reusing `addon/icon.png` is fine).
