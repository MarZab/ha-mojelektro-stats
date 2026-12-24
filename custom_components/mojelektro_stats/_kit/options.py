"""Options in steps (the integration's Configure button), on Home Assistant's own options flow:
OptionsFlowWithReload reloads the entry when the options change, and each form shows the
current values.

    class PantryOptionsFlow(OptionsFlowMenu):
        STEPS: ClassVar[Mapping[str, Any]] = {"shelves": SHELVES_SCHEMA, "alerts": ALERTS_SCHEMA}

    # in the config flow:
    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> PantryOptionsFlow:
        return PantryOptionsFlow()

With one step, Configure shows its form and saves it. With more, it shows a menu of the steps and
Save: each step's changes are kept in the flow, and Save stores them all at once (closing the
dialog keeps nothing). The texts are in translations/en.json under options.step: each step's
fields, and the menu's options (`init.menu_options.<step>` and `save`).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any, ClassVar

from homeassistant.config_entries import ConfigFlowResult, OptionsFlowWithReload

SAVE = "save"
"""The menu's last option: store the changes."""

_STEP = "async_step_"


class OptionsFlowMenu(OptionsFlowWithReload):
    """Options in STEPS: {step id: schema}, in menu order. Override `schema()` for a form that
    depends on the integration's state, and `async_validate()` to refuse values."""

    STEPS: ClassVar[Mapping[str, Any]] = {}

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if reserved := {"init", SAVE} & set(cls.STEPS):
            raise TypeError(f"{cls.__name__}: {sorted(reserved)} are the menu's own steps")
        for step_id in cls.STEPS:  # Home Assistant calls async_step_<step id>
            if _STEP + step_id not in cls.__dict__:
                setattr(cls, _STEP + step_id, _step(step_id))

    def __init__(self) -> None:
        self._options: dict[str, Any] | None = None

    @property
    def options(self) -> dict[str, Any]:
        """The options as this flow has changed them so far (the entry's until a step is sent)."""
        if self._options is None:
            self._options = dict(self.config_entry.options)
        return self._options

    def schema(self, step_id: str) -> Any:
        """The form of a step: STEPS[step_id] by default."""
        return self.STEPS[step_id]

    async def async_validate(self, step_id: str, user_input: dict[str, Any]) -> dict[str, str]:
        """Errors of a sent step, {field or "base": error key in options.error}; none by
        default."""
        return {}

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if len(self.STEPS) == 1:
            return await self._async_step(next(iter(self.STEPS)), user_input)
        return self.async_show_menu(step_id="init", menu_options=[*self.STEPS, SAVE])

    async def async_step_save(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_create_entry(data=self.options)

    async def _async_step(
        self, step_id: str, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        schema = self.schema(step_id)
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self.async_validate(step_id, user_input)
            if not errors:
                for key in schema.schema:  # a cleared optional field is not sent: drop it
                    self.options.pop(str(getattr(key, "schema", key)), None)
                self.options.update(user_input)
                if len(self.STEPS) == 1:
                    return await self.async_step_save()
                return await self.async_step_init()
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                schema, {**self.options, **(user_input or {})}
            ),
            errors=errors,
        )


def _step(step_id: str) -> Callable[..., Awaitable[ConfigFlowResult]]:
    async def step(
        self: OptionsFlowMenu, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._async_step(step_id, user_input)

    step.__name__ = _STEP + step_id
    return step
