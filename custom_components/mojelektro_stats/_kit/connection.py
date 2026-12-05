"""A config flow for an integration that connects to a device or service: the user step asks
for the connection (a host, a token), checks it, and adds the entry; reauth asks again for its
secret fields when the device or service refuses them; reconfigure changes the connection without
adding the integration again.

    class ExampleConfigFlow(ConnectionFlow, domain=DOMAIN):
        CONNECTION = probatio.Schema({...})  # the user step's fields

        async def async_connect(self, data: dict[str, Any]) -> Connected:
            account = await Client(data[CONF_HOST], data[CONF_API_TOKEN]).async_account()
            return Connected(unique_id=account.id, title=account.name)

`async_connect` raises CannotConnect, InvalidAuth or WrongAccount, and Home Assistant's
ConfigEntryAuthFailed (raised in setup or by a coordinator) starts reauth. An integration that asks
for more after the connection (which device, what to sync) overrides `async_connected` and goes on
with its own steps.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import logging
from typing import Any, ClassVar

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.exceptions import HomeAssistantError
import probatio

from .diagnostics import secret_fields

_LOGGER = logging.getLogger(__name__)

USER, REAUTH, RECONFIGURE = "user", "reauth_confirm", "reconfigure"


class CannotConnect(HomeAssistantError):
    """The device or service did not answer (the form shows cannot_connect)."""


class InvalidAuth(HomeAssistantError):
    """The device or service refused the credentials (the form shows invalid_auth)."""


class WrongAccount(HomeAssistantError):
    """The credentials work but are another account's: it cannot see what the entry uses (the
    form shows wrong_account). For a service without an account id to compare."""


@dataclass(frozen=True)
class Connected:
    """What `async_connect` found: the account's or device's own id (None when it has none: the
    entry is then not checked for the same account) and the entry's title."""

    unique_id: str | None
    title: str


class ConnectionFlow(ConfigFlow):
    """Subclass with `domain=DOMAIN`, CONNECTION and `async_connect`."""

    CONNECTION: ClassVar[Any]
    """The user step's schema: the fields `async_connect` needs."""

    async def async_connect(self, data: dict[str, Any]) -> Connected:
        """Check the connection; raise CannotConnect or InvalidAuth."""
        raise NotImplementedError

    async def async_connected(self, data: dict[str, Any], connected: Connected) -> ConfigFlowResult:
        """The user step's connection works (and its account is not added yet): add the entry. An
        integration that asks for more overrides it and goes on with its own steps, ending with
        `async_create_entry`."""
        return self.async_create_entry(title=connected.title, data=data)

    def connection_schema(self, step_id: str) -> Any:
        """The form of a step: CONNECTION; on reauth only its secret fields; on reconfigure its
        secret fields are optional (left empty, the saved value stays)."""
        if step_id == USER:
            return self.CONNECTION
        secrets = secret_fields(self.CONNECTION)
        fields: dict[Any, Any] = {}
        for key, value in self.CONNECTION.schema.items():
            name = str(getattr(key, "schema", key))
            if name in secrets:
                fields[probatio.Optional(name) if step_id == RECONFIGURE else key] = value
            elif step_id == RECONFIGURE:
                fields[key] = value
        return probatio.Schema(fields)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            connected, errors = await self._async_try(user_input)
            if connected is not None:
                if connected.unique_id is not None:
                    await self.async_set_unique_id(connected.unique_id)
                    self._abort_if_unique_id_configured()
                return await self.async_connected(user_input, connected)
        return self._form(USER, user_input, errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            connected, errors = await self._async_try({**entry.data, **user_input})
            if connected is not None:
                return await self._async_update(entry, connected, user_input)
        return self._form(REAUTH, user_input, errors, entry)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = {k: v for k, v in user_input.items() if v not in ("", None)}
            connected, errors = await self._async_try({**entry.data, **user_input})
            if connected is not None:
                return await self._async_update(entry, connected, user_input)
        return self._form(RECONFIGURE, user_input or dict(entry.data), errors, entry)

    async def _async_try(self, data: dict[str, Any]) -> tuple[Connected | None, dict[str, str]]:
        try:
            return await self.async_connect(data), {}
        except InvalidAuth:
            return None, {"base": "invalid_auth"}
        except CannotConnect:
            return None, {"base": "cannot_connect"}
        except WrongAccount:
            return None, {"base": "wrong_account"}
        except Exception:
            _LOGGER.exception("Unexpected error while connecting")
            return None, {"base": "unknown"}

    async def _async_update(
        self, entry: ConfigEntry, connected: Connected, changes: dict[str, Any]
    ) -> ConfigFlowResult:
        """The same account only (a token of another account would show another's data), then
        save and reload."""
        if connected.unique_id is not None and entry.unique_id is not None:
            await self.async_set_unique_id(connected.unique_id)
            self._abort_if_unique_id_mismatch(reason="wrong_account")
        return self.async_update_reload_and_abort(entry, data_updates=changes)

    def _form(
        self,
        step_id: str,
        values: Mapping[str, Any] | None,
        errors: dict[str, str],
        entry: ConfigEntry | None = None,
    ) -> ConfigFlowResult:
        secrets = secret_fields(self.CONNECTION)
        shown = {k: v for k, v in (values or {}).items() if k not in secrets}
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(self.connection_schema(step_id), shown),
            errors=errors,
            description_placeholders={"title": entry.title} if entry is not None else None,
        )
