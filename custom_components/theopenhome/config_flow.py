"""Config flow for THEopenHome."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import CONF_MODULES, DEFAULT_MODULES, DOMAIN, OPTIONAL_MODULES, TITLE


def _schema(default: list[str]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(CONF_MODULES, default=default): SelectSelector(
                SelectSelectorConfig(
                    options=list(OPTIONAL_MODULES),
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                    translation_key=CONF_MODULES,
                )
            )
        }
    )


def _clean(user_input: dict[str, Any]) -> dict[str, Any]:
    chosen = user_input.get(CONF_MODULES, [])
    return {CONF_MODULES: [m for m in OPTIONAL_MODULES if m in chosen]}


class TheOpenHomeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up THEopenHome."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user choose which modules to install."""
        if user_input is not None:
            return self.async_create_entry(title=TITLE, data={}, options=_clean(user_input))
        return self.async_show_form(step_id="user", data_schema=_schema(DEFAULT_MODULES))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return TheOpenHomeOptionsFlow()


class TheOpenHomeOptionsFlow(OptionsFlow):
    """Change which modules are installed."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the module list."""
        if user_input is not None:
            return self.async_create_entry(data=_clean(user_input))
        current = self.config_entry.options.get(CONF_MODULES, DEFAULT_MODULES)
        return self.async_show_form(step_id="init", data_schema=_schema(current))
