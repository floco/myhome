"""Config, reauth and options flows for My Home."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import MyHomeApi, MyHomeAuthError, MyHomeError
from .const import (
    CONF_DAYS_AHEAD,
    CONF_HOME_ID,
    DEFAULT_DAYS_AHEAD,
    DOMAIN,
    MAX_DAYS_AHEAD,
)

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_URL): str,
        vol.Required(CONF_API_TOKEN): str,
        vol.Optional(CONF_VERIFY_SSL, default=True): bool,
    }
)


class MyHomeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up one My Home home as a to-do list."""

    VERSION = 1

    def __init__(self) -> None:
        self._input: dict[str, Any] = {}
        self._homes: list[dict] = []

    def _api(self, data: Mapping[str, Any]) -> MyHomeApi:
        session = async_get_clientsession(self.hass, verify_ssl=data[CONF_VERIFY_SSL])
        return MyHomeApi(session, data[CONF_URL], data[CONF_API_TOKEN])

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = {**user_input, CONF_URL: user_input[CONF_URL].strip().rstrip("/")}
            if "/api/hassio_ingress/" in user_input[CONF_URL]:
                # Ingress needs a browser session; the Supervisor answers 401,
                # which would otherwise read as "invalid token".
                errors["base"] = "cannot_connect"
            else:
                try:
                    homes = await self._api(user_input).get_homes()
                except MyHomeAuthError:
                    errors["base"] = "invalid_auth"
                except MyHomeError:  # unreachable, or not a My Home server (e.g. 404)
                    errors["base"] = "cannot_connect"
                else:
                    if not homes:
                        return self.async_abort(reason="no_homes")
                    self._input = user_input
                    self._homes = homes
                    if len(homes) == 1:
                        result = await self._finish(homes[0], "user", errors)
                        if result is not None:
                            return result
                    else:
                        return await self.async_step_home()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_home(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            home = next(h for h in self._homes if h["id"] == user_input[CONF_HOME_ID])
            result = await self._finish(home, "home", errors)
            if result is not None:
                return result
        return self.async_show_form(
            step_id="home",
            data_schema=vol.Schema(
                {vol.Required(CONF_HOME_ID): vol.In({h["id"]: h["name"] for h in self._homes})}
            ),
            errors=errors,
        )

    async def _finish(
        self, home: dict, step_id: str, errors: dict[str, str]
    ) -> ConfigFlowResult | None:
        """Create the entry, or fill `errors` and return None to re-show the form."""
        await self.async_set_unique_id(home["id"])
        self._abort_if_unique_id_configured()
        error = await self._check_write(self._input, home["id"])
        if error:
            errors["base"] = error
            return None
        return self.async_create_entry(
            title=home["name"], data={**self._input, CONF_HOME_ID: home["id"]}
        )

    async def _check_write(self, data: Mapping[str, Any], home_id: str) -> str | None:
        try:
            if not await self._api(data).can_write(home_id):
                return "read_only"
        except MyHomeAuthError:
            return "invalid_auth"
        except MyHomeError:  # unreachable, or not a My Home server (e.g. 404)
            return "cannot_connect"
        return None

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            data = {**entry.data, CONF_API_TOKEN: user_input[CONF_API_TOKEN]}
            try:
                await self._api(data).get_homes()
            except MyHomeAuthError:
                errors["base"] = "invalid_auth"
            except MyHomeError:  # unreachable, or not a My Home server (e.g. 404)
                errors["base"] = "cannot_connect"
            else:
                error = await self._check_write(data, entry.data[CONF_HOME_ID])
                if error:
                    errors["base"] = error
                else:
                    return self.async_update_reload_and_abort(
                        entry, data_updates={CONF_API_TOKEN: user_input[CONF_API_TOKEN]}
                    )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_API_TOKEN): str}),
            description_placeholders={"home": entry.title},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MyHomeOptionsFlow()


class MyHomeOptionsFlow(OptionsFlow):
    """Choose how many days ahead the list looks."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = self.config_entry.options.get(CONF_DAYS_AHEAD, DEFAULT_DAYS_AHEAD)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_DAYS_AHEAD, default=current): vol.All(
                        vol.Coerce(int), vol.Range(min=0, max=MAX_DAYS_AHEAD)
                    )
                }
            ),
        )
