"""Add a panel (found by DHCP or entered by address, then installed over SSH) or a THEtv (see tv_flow).

These are steps of THEsmartHome's config flow (mixed in there), so panels and TVs
are added and listed under THEsmartHome.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigFlowResult
from homeassistant.const import CONF_NAME, CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig, SelectSelectorMode
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from . import group
from .const import CONF_HOST, CONF_HOST_KEY, CONF_KIND, CONF_MAC, CONF_PANEL_ID, ENTRY_DOMAIN, KIND_PANEL
from .installer import InstallError, InstallResult, async_install, panel_id_from_host
from .tv_flow import TvFlowMixin


def _title(panel_id: str) -> str:
    """kitchen-panel -> Kitchen panel."""
    words = panel_id.replace("_", " ").replace("-", " ").split()
    return " ".join(words).capitalize() if words else "Panel"


class PanelFlowMixin(TvFlowMixin):
    """The steps that add a wall panel or a TV."""

    def _panel_init(self) -> None:
        self._host: str | None = None
        self._mac: str | None = None
        self._panel_id: str | None = None
        self._name: str | None = None
        self._creds: dict[str, str] = {}
        self._task = None
        self._result: InstallResult | None = None
        self._error: InstallError | None = None
        # Several panels from one card: installed one after the other with the same login.
        self._queue: list[dict[str, Any]] = []
        self._results: list[tuple[dict[str, Any], InstallResult | None, InstallError | None]] = []

    # -- Found on the network ------------------------------------------------------

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        panel_id = panel_id_from_host(discovery_info.hostname)
        await self.async_set_unique_id(panel_id)
        self._abort_if_unique_id_configured(updates={CONF_HOST: discovery_info.ip})
        group.remember(
            self.hass,
            group.KIND_PANEL,
            {
                group.KEY: panel_id,
                CONF_PANEL_ID: panel_id,
                CONF_HOST: discovery_info.ip,
                CONF_MAC: format_mac(discovery_info.macaddress),
                CONF_NAME: _title(panel_id),
            },
        )
        if group.joined_other_card(self, group.KIND_PANEL):
            return self.async_abort(reason="already_in_progress")
        return await self.async_step_panel_found()

    async def _panel_rediscovery(self, discovery_info: dict[str, Any]) -> ConfigFlowResult:
        """Found panels or TVs that were not chosen last time get their card back."""
        kind = discovery_info.get(group.CONF_GROUP)
        if kind not in (group.KIND_PANEL, group.KIND_TV, group.KIND_PLAIN_TV) or not group.pending(self.hass, kind):
            return self.async_abort(reason="already_configured")
        if group.joined_other_card(self, kind):
            return self.async_abort(reason="already_in_progress")
        if kind == group.KIND_PLAIN_TV:
            return await self.async_step_plain_tv_found()
        if kind == group.KIND_TV:
            return await self.async_step_tv_found()
        return await self.async_step_panel_found()

    async def async_step_panel_found(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The card. It has no fields, because more panels can join it while it waits."""
        if user_input is not None:
            return await self.async_step_panel_pick()
        return self.async_show_form(step_id="panel_found", data_schema=vol.Schema({}))

    async def async_step_panel_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Every panel found now: which to install."""
        found = group.pending(self.hass, group.KIND_PANEL)
        if not found:
            return self.async_abort(reason="already_configured")
        if user_input is None and len(found) > 1:
            options = [
                {"value": key, "label": f"{info[CONF_NAME]} ({info[CONF_HOST]})"} for key, info in sorted(found.items())
            ]
            return self.async_show_form(
                step_id="panel_pick",
                data_schema=vol.Schema(
                    {
                        vol.Required("panels", default=list(found)): SelectSelector(
                            SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.LIST)
                        )
                    }
                ),
                description_placeholders={"count": str(len(found))},
            )
        chosen = user_input["panels"] if user_input else list(found)
        self._queue = [dict(found[key]) for key in chosen if key in found]
        if not self._queue:
            return self.async_abort(reason="nothing_chosen")
        first = self._queue[0]
        self._host, self._panel_id, self._mac, self._name = first[CONF_HOST], first[CONF_PANEL_ID], first[CONF_MAC], first[CONF_NAME]
        return await self.async_step_credentials()

    # -- Entered by hand -----------------------------------------------------------

    async def async_step_panel(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            panel_id = panel_id_from_host(host)
            await self.async_set_unique_id(panel_id)
            self._abort_if_unique_id_configured(updates={CONF_HOST: host})
            self._host, self._panel_id = host, panel_id
            self._name = user_input.get(CONF_NAME) or _title(panel_id)
            self._creds = {CONF_USERNAME: user_input[CONF_USERNAME], CONF_PASSWORD: user_input[CONF_PASSWORD]}
            return await self.async_step_install()
        return self.async_show_form(
            step_id="panel",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST): str,
                    vol.Optional(CONF_NAME): str,
                    vol.Required(CONF_USERNAME): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )

    async def async_step_credentials(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        many = len(self._queue) > 1
        if user_input is not None:
            if not many:
                self._name = user_input.get(CONF_NAME) or self._name
            self._creds = {CONF_USERNAME: user_input[CONF_USERNAME], CONF_PASSWORD: user_input[CONF_PASSWORD]}
            return await self.async_step_install()
        if self._error:
            errors["base"] = self._error.key
        fields: dict[Any, Any] = {} if many else {vol.Optional(CONF_NAME, default=self._name or ""): str}
        fields[vol.Required(CONF_USERNAME)] = str
        fields[vol.Required(CONF_PASSWORD)] = str
        if many:
            names = ", ".join(p[CONF_NAME] for p in self._queue)
            return self.async_show_form(
                step_id="credentials_many",
                data_schema=vol.Schema(fields),
                description_placeholders={"count": str(len(self._queue)), "names": names},
                errors=errors,
            )
        return self.async_show_form(
            step_id="credentials",
            data_schema=vol.Schema(fields),
            description_placeholders={"host": self._host or "", "name": self._name or ""},
            errors=errors,
        )

    async def async_step_credentials_many(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self.async_step_credentials(user_input)

    # -- Reinstall (a re-flashed panel) ---------------------------------------------

    async def async_step_panel_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Install the panel again, for example after a new SSD. Its settings are kept."""
        entry = self._get_reconfigure_entry()
        self._panel_id = entry.data[CONF_PANEL_ID]
        self._name = entry.title
        errors: dict[str, str] = {}
        if user_input is not None:
            self._host = user_input[CONF_HOST].strip()
            self._creds = {CONF_USERNAME: user_input[CONF_USERNAME], CONF_PASSWORD: user_input[CONF_PASSWORD]}
            return await self.async_step_install()
        if self._error:
            errors["base"] = self._error.key
        return self.async_show_form(
            step_id="panel_reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST, default=self._host or entry.data.get(CONF_HOST, "")): str,
                    vol.Required(CONF_USERNAME): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            description_placeholders={"name": self._name},
            errors=errors,
        )

    # -- Install -------------------------------------------------------------------

    async def async_step_install(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._task is None:
            self._error = None
            self._task = self.hass.async_create_task(self._async_install())
        if not self._task.done():
            return self.async_show_progress(
                step_id="install",
                progress_action="install",
                progress_task=self._task,
                description_placeholders={"host": self._host or ""},
            )
        self._task = None
        return self.async_show_progress_done(next_step_id="failed" if self._error else "finish")

    async def _async_install(self) -> None:
        """Install the panel, or every panel chosen on the card, with the same login."""
        assert self._host and self._panel_id
        queue = self._queue or [
            {CONF_PANEL_ID: self._panel_id, CONF_HOST: self._host, CONF_MAC: self._mac, CONF_NAME: self._name}
        ]
        if len(queue) == 1:
            queue[0][CONF_NAME] = self._name or queue[0].get(CONF_NAME)
        self._results = []
        try:
            for panel in queue:
                try:
                    result = await async_install(
                        self.hass,
                        panel[CONF_HOST],
                        self._creds[CONF_USERNAME],
                        self._creds[CONF_PASSWORD],
                        panel[CONF_PANEL_ID],
                    )
                except InstallError as err:
                    self._results.append((panel, None, err))
                else:
                    self._results.append((panel, result, None))
        finally:
            self._creds = {}  # never kept
        done = [r for r in self._results if r[1] is not None]
        if done:
            panel, self._result, _ = done[-1]
            self._host, self._panel_id, self._mac = panel[CONF_HOST], panel[CONF_PANEL_ID], panel.get(CONF_MAC)
            self._name = panel.get(CONF_NAME)
            self._error = None
        else:
            self._error = self._results[0][2]

    async def async_step_failed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._error
        if self._error.key in ("invalid_auth", "cannot_connect"):
            # Ask again; the error is shown on the form.
            if self.source == SOURCE_RECONFIGURE:
                return await self.async_step_panel_reconfigure()
            return await self.async_step_credentials()
        return self.async_abort(reason=self._error.key, description_placeholders={"detail": self._error.detail})

    async def async_step_finish(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._result and self._panel_id
        if self.source == SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            return self.async_update_reload_and_abort(
                entry,
                data_updates={
                    CONF_HOST: self._host,
                    CONF_MAC: self._result.mac or entry.data.get(CONF_MAC),
                    CONF_HOST_KEY: self._result.host_key,
                },
            )
        done = [(panel, result) for panel, result, err in self._results if result is not None]
        failed = [(panel, err) for panel, result, err in self._results if err is not None]
        # Take the last panel's ID first: adding an entry ends every flow with the same ID.
        await self.async_set_unique_id(self._panel_id, raise_on_progress=False)
        self._abort_if_unique_id_configured()
        for panel, result in done[:-1]:
            await self.hass.config_entries.flow.async_init(
                ENTRY_DOMAIN,
                context={"source": SOURCE_ADD_PANEL},
                data={**_panel_data(panel, result), CONF_NAME: panel.get(CONF_NAME)},
            )
        for panel, _result in done:
            group.forget(self.hass, group.KIND_PANEL, panel[CONF_PANEL_ID])
        if group.pending(self.hass, group.KIND_PANEL):
            group.show_again_later(self.hass, group.KIND_PANEL)
        last = {CONF_PANEL_ID: self._panel_id, CONF_HOST: self._host, CONF_MAC: self._mac, CONF_NAME: self._name}
        args: dict[str, Any] = {}
        if failed:
            args = {
                "description": "partly_installed",
                "description_placeholders": {
                    "failed": ", ".join(f"{p[CONF_NAME]} ({e.key})" for p, e in failed),
                },
            }
        return self.async_create_entry(
            title=self._name or _title(self._panel_id), data=_panel_data(last, self._result), **args
        )

    async def async_step_add_panel(self, data: dict[str, Any]) -> ConfigFlowResult:
        """The other panels installed from one card."""
        await self.async_set_unique_id(data[CONF_PANEL_ID], raise_on_progress=False)
        self._abort_if_unique_id_configured()
        title = data.pop(CONF_NAME, None) or _title(data[CONF_PANEL_ID])
        return self.async_create_entry(title=title, data=data)


SOURCE_ADD_PANEL = "add_panel"


def _panel_data(panel: dict[str, Any], result: InstallResult) -> dict[str, Any]:
    return {
        CONF_KIND: KIND_PANEL,
        CONF_PANEL_ID: panel[CONF_PANEL_ID],
        CONF_HOST: panel[CONF_HOST],
        CONF_MAC: result.mac or panel.get(CONF_MAC),
        CONF_HOST_KEY: result.host_key,
    }
