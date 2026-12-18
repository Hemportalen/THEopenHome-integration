"""Config flow for THEsmartHome."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_INTEGRATION_DISCOVERY,
    SOURCE_ZEROCONF,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.service_info.hassio import HassioServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.helpers.selector import (
    AreaSelector,
    BooleanSelector,
    ConversationAgentSelector,
    ConversationAgentSelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_AGENT,
    CONF_AGENT_NO_CONTROL,
    CONF_APPLY,
    CONF_BRAIN_TOKEN,
    CONF_BRAIN_URL,
    CONF_AREA,
    CONF_HOST,
    CONF_KIND,
    CONF_MAC,
    CONF_COMPANIONS,
    CONF_MODULES,
    CONF_NAME,
    CONF_PEOPLE,
    CONF_PORT,
    CONF_QUIET_END,
    CONF_QUIET_START,
    CONF_REPLY,
    CONF_SLOTS,
    CONF_SPEAK_SUGGESTIONS,
    CONF_SPEAKER,
    CONF_SUGGESTIONS,
    DEFAULT_MODULES,
    DOMAIN,
    HOUSE_UNIQUE_ID,
    KIND_HOUSE,
    KIND_PRESENCE,
    KIND_SATELLITE1,
    KIND_WALLSWITCH,
    KIND_WEATHER,
    OPTIONAL_MODULES,
    REPLIES,
    REPLY_SATELLITE,
    REPLY_SPEAKER,
    TITLE,
    WEATHER_UNIQUE_ID,
)
from .const import AI_BRAIN, AI_HOME_ASSISTANT, CONF_AI_TASK, CONF_SUGGEST_AI, CONF_VOICE_ID
from . import brain_link, new_owner, roles, satellite1, speakers, voice_id, wakeword, weather_station

CONF_PERSON_ENTITY = "person"
from .devices import (
    DEVICE_TYPES,
    ESPHOME_PORT,
    DeviceType,
    async_add_to_esphome,
    async_apply_name_and_area,
    device_for_mac,
    device_type_for_project,
    entry_kind,
    forget,
    house_entry,
    mac_from_txt,
    pending,
    registry_devices,
    remember,
)
from .panels import group as panel_group

from .panels.config_flow import PanelFlowMixin
from .panels.const import KIND_PANEL, KIND_TV, PANEL_KINDS
from .panels.migrate import migrate_flow_args
from . import rename
from .wallswitch import (
    DEFAULT_STEP,
    HELD_NONE,
    KNOB_CATEGORIES,
    MODULE_KNOB,
    MODULE_TOGGLE,
    NUM_SLOTS,
    STEP_SIZES,
    TOGGLE_CATEGORIES,
    async_find_controllers,
    async_find_slots,
    module_type,
    slot_address,
)

# Labels built at run time (menu entries name real modules, so they cannot
# come from strings.json).
MENU_TEXT = {
    "en": {"save": "Save and close", "not_set": "not set up", "gone": "not found", "weather": "Weather station", "other": "Other brand", "panel": "Wall panel (THEhomePanel)"},
    "sv": {"save": "Spara och stäng", "not_set": "inte inställd", "gone": "hittas inte", "weather": "Väderstation", "other": "Annat märke", "panel": "Väggpanel (THEhomePanel)"},
}

BRAIN_SERVICE = "_theaibrain._tcp.local."  # THEaiBrain on a computer (discovery.py in THEaiBrain)


def _schema(default: list[str], companions: bool = True) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(CONF_MODULES, default=default): SelectSelector(
                SelectSelectorConfig(
                    options=list(OPTIONAL_MODULES),
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                    translation_key=CONF_MODULES,
                )
            ),
            vol.Optional(CONF_COMPANIONS, default=companions): BooleanSelector(),
        }
    )


def _clean(user_input: dict[str, Any]) -> dict[str, Any]:
    chosen = user_input.get(CONF_MODULES, [])
    return {
        CONF_MODULES: [m for m in OPTIONAL_MODULES if m in chosen],
        CONF_COMPANIONS: bool(user_input.get(CONF_COMPANIONS, True)),
    }


class TheSmartHomeConfigFlow(PanelFlowMixin, ConfigFlow, domain=DOMAIN):
    """Set up the house, or add THEsmartHome devices.

    Devices of one type found on the network share one card: the first
    discovery shows it, later ones join it (see devices.py). The steps for
    wall panels and THEtv are in panels/config_flow.py and panels/tv_flow.py.
    """

    VERSION = 1

    def __init__(self) -> None:
        self._panel_init()
        self._dtype: DeviceType | None = None
        self._chosen: list[str] = []
        self._index = 0
        self._found: dict[str, dict[str, Any]] = {}
        self._added: list[dict[str, Any]] = []
        self._brand: weather_station.Brand | None = None

    # -- The house ----------------------------------------------------------

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """First the house (modules); after that, add devices."""
        if house_entry(self.hass) is None and rename.old_entries(self.hass):
            return await self.async_step_move()
        if house_entry(self.hass) is not None:
            return await self.async_step_add()
        if user_input is not None:
            await self.async_set_unique_id(HOUSE_UNIQUE_ID)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=TITLE, data={CONF_KIND: KIND_HOUSE}, options=_clean(user_input)
            )
        return self.async_show_form(step_id="user", data_schema=_schema(DEFAULT_MODULES))

    async def async_step_add(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Add by hand: the devices Home Assistant knows about and not added yet, or a weather station."""
        kinds = [k for k, dtype in DEVICE_TYPES.items() if self._candidates(dtype)]
        if not any(e.unique_id == WEATHER_UNIQUE_ID for e in self._async_current_entries(include_ignore=False)):
            kinds.append(KIND_WEATHER)
        # A wall panel (installed over SSH) or a THEtv (by its address), always.
        kinds += [KIND_PANEL, KIND_TV]
        if user_input is not None:
            kind = user_input["kind"]
            if kind == KIND_WEATHER:
                return await self.async_step_weather()
            if kind == KIND_PANEL:
                return await self.async_step_panel()
            if kind == KIND_TV:
                return await self.async_step_tv()
            self._dtype = DEVICE_TYPES[kind]
            return await self.async_step_found()
        labels = {k: DEVICE_TYPES[k].label for k in kinds if k in DEVICE_TYPES}
        labels[KIND_WEATHER] = _text(self.hass, "weather")
        labels[KIND_PANEL] = _text(self.hass, "panel")
        labels[KIND_TV] = "THEtv"
        return self.async_show_form(
            step_id="add",
            data_schema=vol.Schema(
                {
                    vol.Required("kind"): SelectSelector(
                        SelectSelectorConfig(
                            options=[{"value": k, "label": labels[k]} for k in kinds],
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    # -- A weather station ----------------------------------------------------

    async def async_step_weather(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Which brand: it decides the instructions and where to look for the station."""
        await self.async_set_unique_id(WEATHER_UNIQUE_ID)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            self._brand = weather_station.BRANDS[user_input[weather_station.CONF_BRAND]]
            if not weather_station.brand_installed(self.hass, self._brand):
                return await self.async_step_weather_integration()
            return await self.async_step_weather_station()
        options = [
            {"value": b.key, "label": b.label or _text(self.hass, "other")} for b in weather_station.BRANDS.values()
        ]
        return self.async_show_form(
            step_id="weather",
            data_schema=vol.Schema(
                {
                    vol.Required(weather_station.CONF_BRAND, default="ecowitt"): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                    )
                }
            ),
        )

    async def async_step_weather_integration(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The brand's own integration is missing: how to add it, then check again."""
        assert self._brand is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            if weather_station.brand_installed(self.hass, self._brand):
                return await self.async_step_weather_station()
            errors["base"] = "integration_missing"
        return self.async_show_form(
            step_id="weather_integration",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={
                "brand": self._brand.label,
                "link": f"https://my.home-assistant.io/redirect/config_flow_start/?domain={self._brand.integration}",
                "help": _weather_help(self.hass, self._brand.key),
            },
        )

    async def async_step_weather_station(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Which device is the station (several for Netatmo's modules), its name and room."""
        assert self._brand is not None
        stations, default = weather_station.find_stations(self.hass, self._brand)
        if not stations:
            return self.async_abort(
                reason="no_weather_station", description_placeholders={"brand": self._brand.label or _text(self.hass, "other")}
            )
        errors: dict[str, str] = {}
        if user_input is not None:
            devices = [d for d in user_input.get(weather_station.CONF_DEVICES, []) if d in stations]
            if not devices or not weather_station.find_sensors(self.hass, devices):
                errors["base"] = "no_weather_values"
            else:
                area = user_input.get(CONF_AREA)
                if area:
                    registry = dr.async_get(self.hass)
                    for device_id in devices:
                        registry.async_update_device(device_id, area_id=area)
                chosen = weather_station.find_sensors(self.hass, devices)
                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data={
                        CONF_KIND: KIND_WEATHER,
                        weather_station.CONF_BRAND: self._brand.key,
                        weather_station.CONF_DEVICES: devices,
                        CONF_NAME: user_input[CONF_NAME],
                        CONF_AREA: area,
                    },
                    description="weather_station",
                    description_placeholders={"values": weather_station.summary(self.hass, chosen, self.hass.config.language)},
                )
        return self.async_show_form(
            step_id="weather_station",
            data_schema=_weather_schema(stations, default or list(stations)[:1], _text(self.hass, "weather")),
            errors=errors,
            description_placeholders={"brand": self._brand.label or _text(self.hass, "other")},
        )

    # -- Found on the network ------------------------------------------------

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        """An ESPHome device announced itself; is it one of ours? Or a THEtv, or a TV that may get it."""
        if discovery_info.type == BRAIN_SERVICE:
            return await self._brain_zeroconf(discovery_info)
        if discovery_info.type != "_esphomelib._tcp.local.":
            return await self._tv_zeroconf(discovery_info)
        props = discovery_info.properties
        dtype = device_type_for_project(str(props.get("project_name", "")))
        mac = mac_from_txt(props.get("mac"))
        if dtype is None or mac is None:
            return self.async_abort(reason="not_supported")
        for entry in self._async_current_entries(include_ignore=False):
            if entry.unique_id == mac:
                if entry.data.get(CONF_HOST) != discovery_info.host:
                    self.hass.config_entries.async_update_entry(
                        entry, data={**entry.data, CONF_HOST: discovery_info.host}
                    )
                return self.async_abort(reason="already_configured")
        remember(
            self.hass,
            dtype.kind,
            {
                CONF_MAC: mac,
                CONF_HOST: discovery_info.host,
                CONF_PORT: discovery_info.port or ESPHOME_PORT,
                CONF_NAME: str(props.get("friendly_name") or discovery_info.name.split(".")[0]),
            },
        )
        return await self._async_group(dtype)

    async def async_step_integration_discovery(self, discovery_info: dict[str, Any]) -> ConfigFlowResult:
        """Started by THEsmartHome itself when found devices are left after a flow."""
        if panel_group.CONF_GROUP in discovery_info:
            return await self._panel_rediscovery(discovery_info)
        dtype = DEVICE_TYPES.get(discovery_info.get(CONF_KIND, ""))
        if dtype is None:
            return self.async_abort(reason="not_supported")
        return await self._async_group(dtype)

    # -- THEaiBrain as an app in Home Assistant --------------------------------

    # -- THEaiBrain on a computer, found on the network ----------------------------

    def _house(self):
        return next(
            (e for e in self._async_current_entries(include_ignore=False) if entry_kind(e) == KIND_HOUSE), None
        )

    async def _brain_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        """THEaiBrain announced itself on a computer: offer it as the house's brain."""
        house = self._house()
        if house is None:
            return self.async_abort(reason="house_first")
        url = f"http://{discovery_info.host}:{discovery_info.port or 8765}"
        name = discovery_info.name.removesuffix("." + BRAIN_SERVICE)
        await self.async_set_unique_id(f"theaibrain_{discovery_info.properties.get('id') or discovery_info.host}")
        self._abort_if_unique_id_configured()
        current, token = house.options.get(CONF_BRAIN_URL), house.options.get(CONF_BRAIN_TOKEN)
        if current == url:
            return self.async_abort(reason="already_configured")
        if token:
            # The brain already in use, on a new address? Then just follow it.
            try:
                await brain_link.async_check(self.hass, url, token)
            except brain_link.BrainError:
                pass
            else:
                self.hass.config_entries.async_update_entry(house, options={**house.options, CONF_BRAIN_URL: url})
                return self.async_abort(reason="already_configured")
        self._found_brain = (house.entry_id, url, name)
        self.context["title_placeholders"] = {"name": name}
        return await self.async_step_brain_found()

    async def async_step_brain_found(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry_id, url, name = self._found_brain
        house = self.hass.config_entries.async_get_entry(entry_id)
        errors: dict[str, str] = {}
        if user_input is not None and house is not None:
            try:
                token = await brain_link.async_pair(self.hass, url)
                await brain_link.async_check(self.hass, url, token)
            except brain_link.BrainError as err:
                errors["base"] = str(err) if str(err) in ("pairing_closed", "invalid_token") else "cannot_connect"
            else:
                self.hass.config_entries.async_update_entry(
                    house, options={**house.options, CONF_BRAIN_URL: url, CONF_BRAIN_TOKEN: token}
                )
                return self.async_abort(reason="brain_added")
        current = house.options.get(CONF_BRAIN_URL) if house else None
        return self.async_show_form(
            step_id="brain_found",
            description_placeholders={"name": name, "url": url, "current": current or "-"},
            errors=errors,
        )

    async def async_step_hassio(self, discovery_info: HassioServiceInfo) -> ConfigFlowResult:
        """The THEaiBrain app said where it is: offer it as the house's brain."""
        config = discovery_info.config
        try:
            url = f"http://{config['host']}:{int(config['port'])}"
            token = str(config["token"])
        except (KeyError, TypeError, ValueError):
            return self.async_abort(reason="not_supported")
        house = self._house()
        if house is None:
            # THEsmartHome is not set up yet; the app tells Home Assistant again at its next start.
            return self.async_abort(reason="house_first")
        await self.async_set_unique_id("theaibrain_app")
        self._abort_if_unique_id_configured()
        if house.options.get(CONF_BRAIN_URL) == url and house.options.get(CONF_BRAIN_TOKEN) == token:
            return self.async_abort(reason="already_configured")
        self._app_brain = (house.entry_id, url, token)
        self.context["title_placeholders"] = {"name": "THEaiBrain"}
        return await self.async_step_hassio_confirm()

    async def async_step_hassio_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry_id, url, token = self._app_brain
        house = self.hass.config_entries.async_get_entry(entry_id)
        errors: dict[str, str] = {}
        if user_input is not None and house is not None:
            try:
                await brain_link.async_check(self.hass, url, token)
            except brain_link.BrainError as err:
                errors["base"] = str(err) if str(err) in ("invalid_token", "cannot_connect") else "cannot_connect"
            else:
                # Saving the options reloads THEsmartHome, which then talks to the app.
                self.hass.config_entries.async_update_entry(
                    house, options={**house.options, CONF_BRAIN_URL: url, CONF_BRAIN_TOKEN: token}
                )
                return self.async_abort(reason="brain_added")
        current = house.options.get(CONF_BRAIN_URL) if house else None
        return self.async_show_form(
            step_id="hassio_confirm",
            description_placeholders={"current": current or "-"},
            errors=errors,
        )

    async def _async_group(self, dtype: DeviceType) -> ConfigFlowResult:
        """Join the card for this type if there is one, else become it."""
        for flow in self._async_in_progress(include_uninitialized=True):
            if flow["flow_id"] != self.flow_id and flow["context"].get(CONF_KIND) == dtype.kind:
                _update_count(flow["context"], dtype, len(pending(self.hass, dtype.kind)))
                return self.async_abort(reason="already_in_progress")
        if not self._candidates(dtype):
            return self.async_abort(reason="already_configured")
        self._dtype = dtype
        self.context[CONF_KIND] = dtype.kind
        _update_count(self.context, dtype, len(pending(self.hass, dtype.kind)))
        return await self.async_step_found()

    def _candidates(self, dtype: DeviceType) -> dict[str, dict[str, Any]]:
        """Found and not added: from the network, and from ESPHome's devices."""
        added = {entry.unique_id for entry in self._async_current_entries()}
        found = dict(pending(self.hass, dtype.kind))
        for mac, device in registry_devices(self.hass, dtype).items():
            if mac not in added and mac not in found:
                found[mac] = {CONF_MAC: mac, CONF_NAME: device.name_by_user or device.name or dtype.label}
        return {mac: info for mac, info in found.items() if mac not in added}

    async def async_step_found(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The card. It has no fields, because more devices can join it while it waits."""
        assert self._dtype is not None
        if user_input is not None or self.source not in (SOURCE_ZEROCONF, SOURCE_INTEGRATION_DISCOVERY):
            return await self.async_step_pick()
        return self.async_show_form(
            step_id="found", data_schema=vol.Schema({}), description_placeholders={"type": self._dtype.label}
        )

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Every device of this type found now: which to add."""
        assert self._dtype is not None
        if user_input is None:
            self._found = self._candidates(self._dtype)
            if not self._found:
                return self.async_abort(reason="already_configured")
        if user_input is not None:
            self._chosen = [mac for mac in user_input.get("devices", []) if mac in self._found]
            if not self._chosen:
                return self.async_abort(reason="nothing_chosen")
            self._index = 0
            return await self.async_step_device()
        options = [
            {"value": mac, "label": _label(info)} for mac, info in sorted(self._found.items(), key=lambda i: _label(i[1]))
        ]
        return self.async_show_form(
            step_id="pick",
            data_schema=vol.Schema(
                {
                    vol.Required("devices", default=list(self._found)): SelectSelector(
                        SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.LIST)
                    )
                }
            ),
            description_placeholders={"type": self._dtype.label, "count": str(len(self._found))},
        )

    async def async_step_device(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Room and name, one device at a time."""
        assert self._dtype is not None
        mac = self._chosen[self._index]
        info = self._found[mac]
        if user_input is not None:
            self._added.append(
                {
                    **info,
                    CONF_KIND: self._dtype.kind,
                    CONF_NAME: user_input[CONF_NAME],
                    CONF_AREA: user_input.get(CONF_AREA),
                }
            )
            self._index += 1
            if self._index < len(self._chosen):
                return await self.async_step_device()
            return await self._async_finish()
        return self.async_show_form(
            step_id="device",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default=info.get(CONF_NAME) or self._dtype.label): TextSelector(),
                    vol.Optional(CONF_AREA): AreaSelector(),
                }
            ),
            description_placeholders={
                "type": self._dtype.label,
                "device": _label(info),
                "number": str(self._index + 1),
                "count": str(len(self._chosen)),
            },
        )

    async def _async_finish(self) -> ConfigFlowResult:
        """Add every chosen device: the last one ends this flow."""
        assert self._dtype is not None
        *others, last = self._added
        for info in self._added:
            await async_add_to_esphome(self.hass, info)
        for info in others:
            await self.hass.config_entries.flow.async_init(
                DOMAIN, context={"source": SOURCE_ADD_DEVICE}, data=info
            )
        for info in self._added:
            forget(self.hass, self._dtype.kind, info[CONF_MAC])
        if pending(self.hass, self._dtype.kind):
            _show_again_later(self.hass, self._dtype.kind)
        await self.async_set_unique_id(last[CONF_MAC], raise_on_progress=False)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(**_entry_args(last))

    async def async_step_add_device(self, data: dict[str, Any]) -> ConfigFlowResult:
        """Add one device without asking (the other devices of a card, and moved settings)."""
        await self.async_set_unique_id(data[CONF_MAC], raise_on_progress=False)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(**_entry_args(data))

    # -- Reconfigure ---------------------------------------------------------

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The house: its modules. A device: its name and room. A panel: install it again. A TV: its power button."""
        entry = self._get_reconfigure_entry()
        if entry_kind(entry) == KIND_PANEL:
            return await self.async_step_panel_reconfigure(user_input)
        if entry_kind(entry) == KIND_TV:
            return await self._tv_reconfigure(entry)
        if entry_kind(entry) == KIND_HOUSE:
            if user_input is not None:
                return self.async_update_reload_and_abort(entry, options={**entry.options, **_clean(user_input)})
            current = entry.options.get(CONF_MODULES, DEFAULT_MODULES)
            return self.async_show_form(
                step_id="reconfigure", data_schema=_schema(current, entry.options.get(CONF_COMPANIONS, True))
            )
        if entry_kind(entry) == KIND_WEATHER:
            return await self.async_step_reconfigure_weather()

        mac = entry.data[CONF_MAC]
        device = device_for_mac(self.hass, mac)
        if user_input is not None:
            name = user_input[CONF_NAME]
            async_apply_name_and_area(self.hass, mac, name, user_input.get(CONF_AREA))
            return self.async_update_reload_and_abort(
                entry,
                title=name,
                data={**entry.data, CONF_NAME: name, CONF_AREA: user_input.get(CONF_AREA), CONF_APPLY: False},
            )
        name = (device.name_by_user or device.name) if device else entry.title
        area = device.area_id if device else entry.data.get(CONF_AREA)
        return self.async_show_form(
            step_id="reconfigure_device",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default=name or entry.title): TextSelector(),
                    vol.Optional(CONF_AREA, description=_suggest(area)): AreaSelector(),
                }
            ),
            description_placeholders={"name": entry.title},
        )

    async def async_step_reconfigure_device(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self.async_step_reconfigure(user_input)

    async def async_step_reconfigure_weather(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Another station, or another module of it."""
        entry = self._get_reconfigure_entry()
        brand = weather_station.BRANDS.get(entry.data.get(weather_station.CONF_BRAND, ""), weather_station.BRANDS["other"])
        stations, _default = weather_station.find_stations(self.hass, brand)
        current = [d for d in entry.data.get(weather_station.CONF_DEVICES, []) if d in stations]
        errors: dict[str, str] = {}
        if user_input is not None:
            devices = [d for d in user_input.get(weather_station.CONF_DEVICES, []) if d in stations]
            if not devices or not weather_station.find_sensors(self.hass, devices):
                errors["base"] = "no_weather_values"
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    title=user_input[CONF_NAME],
                    data={
                        **entry.data,
                        weather_station.CONF_DEVICES: devices,
                        CONF_NAME: user_input[CONF_NAME],
                        CONF_AREA: user_input.get(CONF_AREA),
                    },
                )
        return self.async_show_form(
            step_id="reconfigure_weather",
            data_schema=_weather_schema(stations, current, entry.title, entry.data.get(CONF_AREA)),
            errors=errors,
            description_placeholders={"name": entry.title},
        )

    async def async_step_move(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """THEopenHome is set up: move it to THEsmartHome (see rename.py)."""
        if user_input is not None:
            moved = await rename.async_move(self.hass)
            return self.async_abort(reason="renamed", description_placeholders={"count": str(moved)})
        return self.async_show_form(
            step_id="move",
            data_schema=vol.Schema({}),
            description_placeholders={"count": str(len(rename.old_entries(self.hass)))},
        )

    async def async_step_rename(self, data: dict[str, Any]) -> ConfigFlowResult:
        """An entry from THEopenHome, made by rename.async_move."""
        await self.async_set_unique_id(data["unique_id"], raise_on_progress=False)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(**rename.flow_args(data))

    async def async_step_migrate(self, data: dict[str, Any]) -> ConfigFlowResult:
        """A panel or TV from THEhomeDisplay (see panels/migrate.py)."""
        await self.async_set_unique_id(data["unique_id"], raise_on_progress=False)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(**migrate_flow_args(data))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return TheSmartHomeOptionsFlow()

    @classmethod
    @callback
    def async_supports_options_flow(cls, config_entry: ConfigEntry) -> bool:
        """A panel's settings are on the panel; a TV's power button is under Reconfigure."""
        return entry_kind(config_entry) not in PANEL_KINDS


SOURCE_ADD_DEVICE = "add_device"


def _text(hass: HomeAssistant, key: str) -> str:
    lang = "sv" if (hass.config.language or "").startswith("sv") else "en"
    return MENU_TEXT[lang][key]


# How each brand's station gets into Home Assistant, before THEsmartHome can use it.
WEATHER_HELP = {
    "sv": {
        "ecowitt": "Lägg till integrationen Ecowitt i Home Assistant. Den visar en adress och en sökväg. Skriv in dem i appen WS View Plus (eller på gatewayens webbsida) under Weather Services › Customized, protokoll Ecowitt, intervall 16 sekunder.",
        "fineoffset": "Fine Offset-stationer säljs under många namn (Froggit, Sainlogic, Bresser WiFi, Misol m.fl.) och talar samma språk som Ecowitt. Lägg till integrationen Ecowitt och ställ in stationen på samma sätt: Weather Services › Customized, protokoll Ecowitt.",
        "netatmo": "Lägg till integrationen Netatmo och logga in med ditt Netatmo-konto. Utomhusmodulen, vindmätaren och regnmätaren blir egna enheter. Välj alla som hör till stationen i nästa steg.",
        "tempest": "Lägg till integrationen WeatherFlow. Den hittar Tempest-hubben i nätverket av sig själv, utan konto. (WeatherFlow Cloud fungerar också.)",
        "davis": "Davis WeatherLink Live läses av den fristående integrationen WeatherLink (HACS). Installera den, lägg till den och ange WeatherLink Live-enhetens adress.",
        "ambient": "Lägg till integrationen Ambient Weather Station med API-nyckel och applikationsnyckel från ambientweather.net.",
        "other": "Lägg till stationens egen integration i Home Assistant först. Stationer som skickar via 433 MHz (t.ex. Bresser, Oregon Scientific) fungerar med rtl_433 och MQTT.",
    },
    "en": {
        "ecowitt": "Add the Ecowitt integration in Home Assistant. It shows an address and a path. Enter them in the WS View Plus app (or the gateway's web page) under Weather Services › Customized, protocol Ecowitt, interval 16 seconds.",
        "fineoffset": "Fine Offset stations are sold under many names (Froggit, Sainlogic, Bresser WiFi, Misol and others) and speak the same protocol as Ecowitt. Add the Ecowitt integration and set up the station the same way: Weather Services › Customized, protocol Ecowitt.",
        "netatmo": "Add the Netatmo integration and sign in with your Netatmo account. The outdoor module, wind gauge and rain gauge become devices of their own. Choose all that belong to the station in the next step.",
        "tempest": "Add the WeatherFlow integration. It finds the Tempest hub on the network by itself, without an account. (WeatherFlow Cloud works too.)",
        "davis": "Davis WeatherLink Live is read by the community integration WeatherLink (HACS). Install it, add it and enter the WeatherLink Live's address.",
        "ambient": "Add the Ambient Weather Station integration with the API key and application key from ambientweather.net.",
        "other": "Add the station's own integration in Home Assistant first. Stations that send on 433 MHz (Bresser, Oregon Scientific …) work with rtl_433 and MQTT.",
    },
}


def _weather_help(hass: HomeAssistant, brand: str) -> str:
    lang = "sv" if (hass.config.language or "").startswith("sv") else "en"
    return WEATHER_HELP[lang].get(brand, WEATHER_HELP[lang]["other"])


def _weather_schema(stations: dict[str, str], chosen: list[str], name: str, area: str | None = None) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(weather_station.CONF_DEVICES, default=chosen): SelectSelector(
                SelectSelectorConfig(
                    options=[{"value": d, "label": n} for d, n in sorted(stations.items(), key=lambda i: i[1])],
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                )
            ),
            vol.Required(CONF_NAME, default=name): TextSelector(),
            vol.Optional(CONF_AREA, description=_suggest(area)): AreaSelector(),
        }
    )


def _label(info: dict[str, Any]) -> str:
    name = info.get(CONF_NAME) or info[CONF_MAC]
    host = info.get(CONF_HOST)
    return f"{name} ({host})" if host else str(name)


def _update_count(context: dict[str, Any], dtype: DeviceType, count: int) -> None:
    """The card's title: "THEwallSwitch (3)"."""
    context["title_placeholders"] = {"name": f"{dtype.label} ({max(count, 1)})"}


def _entry_args(info: dict[str, Any]) -> dict[str, Any]:
    data = {
        CONF_KIND: info[CONF_KIND],
        CONF_MAC: info[CONF_MAC],
        CONF_NAME: info.get(CONF_NAME),
        CONF_AREA: info.get(CONF_AREA),
        CONF_APPLY: CONF_SLOTS not in info,
    }
    if info.get(CONF_HOST):
        data[CONF_HOST] = info[CONF_HOST]
    title = info.get(CONF_NAME) or DEVICE_TYPES[info[CONF_KIND]].label
    options = {CONF_SLOTS: info.get(CONF_SLOTS, {})} if info[CONF_KIND] == KIND_WALLSWITCH else {}
    return {"title": title, "data": data, "options": options}


@callback
def _show_again_later(hass: HomeAssistant, kind: str) -> None:
    """Devices that were found but not chosen get their card back."""

    @callback
    def _start(_now: Any) -> None:
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN, context={"source": SOURCE_INTEGRATION_DISCOVERY}, data={CONF_KIND: kind}
            )
        )

    async_call_later(hass, 1, _start)


def _select(options: list[str], key: str) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN, translation_key=key)
    )


def _suggest(value: Any) -> dict[str, Any]:
    return {"suggested_value": value} if value not in (None, "") else {}


def _entity(domains: tuple[str, ...]) -> EntitySelector:
    return EntitySelector(EntitySelectorConfig(domain=list(domains)))


def _percent(minimum: int = 0) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(min=minimum, max=100, step=1, unit_of_measurement="%", mode=NumberSelectorMode.BOX)
    )


class TheSmartHomeOptionsFlow(OptionsFlow):
    """The house: its modules. A THEwallSwitch: what each of its modules does. A Satellite1: its voice settings."""

    def __init__(self) -> None:
        self._ws: dict[str, dict[str, dict[str, Any]]] | None = None
        self._controller: str | None = None
        self._slot: int | None = None
        self._draft: dict[str, Any] = {}
        self._person: str = ""
        self._satellite: str = ""
        self._record_task: asyncio.Task[wakeword.Recording] | None = None

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        kind = entry_kind(self.config_entry)
        if kind == KIND_WALLSWITCH:
            return await self.async_step_wallswitch()
        if kind == KIND_WEATHER:
            return await self.async_step_weather_values()
        if kind == KIND_PRESENCE:
            # Drawn by touch: the room, the zones, and the rest, on a wall panel.
            return self.async_abort(reason="presence_on_panel")
        if kind == KIND_SATELLITE1:
            options = ["role", "reply", "satellite1"]
        else:
            options = ["modules", "assistant", "people", "wake_word", "new_owner"]
        return self.async_show_menu(step_id="init", menu_options=options)

    # ------------------------------------------------------------ The house AI

    async def async_step_weather_values(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """What the station gives the house. Saving labels the sensors again."""
        devices = list(self.config_entry.data.get(weather_station.CONF_DEVICES, []))
        if user_input is not None:
            weather_station.async_apply(self.hass, devices)
            return self.async_create_entry(data=dict(self.config_entry.options))
        chosen = weather_station.find_sensors(self.hass, devices)
        return self.async_show_form(
            step_id="weather_values",
            data_schema=vol.Schema({}),
            description_placeholders={"name": self.config_entry.title, "values": weather_station.summary(self.hass, chosen, self.hass.config.language)},
        )

    async def async_step_assistant(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The two assistants THEsmartHome passes questions on to, and who writes THEaiBrain's suggestions."""
        options = self.config_entry.options
        errors: dict[str, str] = {}
        if user_input is not None:
            url = (user_input.get(CONF_BRAIN_URL) or "").strip().rstrip("/")
            token = (user_input.get(CONF_BRAIN_TOKEN) or "").strip() or options.get(CONF_BRAIN_TOKEN, "")
            own = er.async_get(self.hass).async_get_entity_id("conversation", DOMAIN, f"{self.config_entry.entry_id}-assistant")
            for key in (CONF_AGENT, CONF_AGENT_NO_CONTROL):
                if own and user_input.get(key) == own:
                    errors[key] = "own_agent"  # it would pass every question on to itself
            if url and not errors:
                if not url.startswith(("http://", "https://")):
                    url = f"http://{url}"
                try:
                    await brain_link.async_check(self.hass, url, token)
                except brain_link.BrainError as err:
                    errors[CONF_BRAIN_URL] = str(err) if str(err) in ("invalid_token", "cannot_connect") else "cannot_connect"
            if not errors:
                new = {k: v for k, v in options.items() if k not in (CONF_BRAIN_URL, CONF_BRAIN_TOKEN)}
                new.update(
                    {
                        CONF_AGENT: user_input.get(CONF_AGENT),
                        CONF_AGENT_NO_CONTROL: user_input.get(CONF_AGENT_NO_CONTROL),
                        CONF_SUGGESTIONS: user_input.get(CONF_SUGGESTIONS, True),
                        CONF_SPEAK_SUGGESTIONS: user_input.get(CONF_SPEAK_SUGGESTIONS, False),
                        CONF_QUIET_START: int(user_input.get(CONF_QUIET_START, 23)),
                        CONF_QUIET_END: int(user_input.get(CONF_QUIET_END, 6)),
                        CONF_VOICE_ID: user_input.get(CONF_VOICE_ID, True),
                        CONF_SUGGEST_AI: user_input.get(CONF_SUGGEST_AI, AI_BRAIN),
                        CONF_AI_TASK: user_input.get(CONF_AI_TASK),
                    }
                )
                if url:
                    new[CONF_BRAIN_URL] = url
                    new[CONF_BRAIN_TOKEN] = token
                return self.async_create_entry(data=new)
        agents = ConversationAgentSelector(ConversationAgentSelectorConfig())
        hour = NumberSelector(NumberSelectorConfig(min=0, max=23, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="h"))
        return self.async_show_form(
            step_id="assistant",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_AGENT, description=_suggest(options.get(CONF_AGENT))): agents,
                    vol.Optional(CONF_AGENT_NO_CONTROL, description=_suggest(options.get(CONF_AGENT_NO_CONTROL))): agents,
                    vol.Optional(CONF_BRAIN_URL, description=_suggest(options.get(CONF_BRAIN_URL))): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.URL)
                    ),
                    vol.Optional(CONF_BRAIN_TOKEN): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
                    vol.Required(CONF_SUGGESTIONS, default=options.get(CONF_SUGGESTIONS, True)): BooleanSelector(),
                    vol.Required(CONF_SUGGEST_AI, default=options.get(CONF_SUGGEST_AI, AI_BRAIN)): SelectSelector(
                        SelectSelectorConfig(
                            options=[AI_BRAIN, AI_HOME_ASSISTANT], translation_key=CONF_SUGGEST_AI, mode=SelectSelectorMode.LIST
                        )
                    ),
                    vol.Optional(CONF_AI_TASK, description=_suggest(options.get(CONF_AI_TASK))): EntitySelector(
                        EntitySelectorConfig(domain="ai_task")
                    ),
                    vol.Required(CONF_SPEAK_SUGGESTIONS, default=options.get(CONF_SPEAK_SUGGESTIONS, False)): BooleanSelector(),
                    vol.Required(CONF_QUIET_START, default=options.get(CONF_QUIET_START, 23)): hour,
                    vol.Required(CONF_QUIET_END, default=options.get(CONF_QUIET_END, 6)): hour,
                    vol.Required(CONF_VOICE_ID, default=options.get(CONF_VOICE_ID, True)): BooleanSelector(),
                }
            ),
            errors=errors,
        )

    # ------------------------------------------------------------ People (who is speaking)

    async def async_step_people(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose a person, then their role. It follows them wherever they speak."""
        if user_input is not None:
            self._person = user_input[CONF_PERSON_ENTITY]
            return await self.async_step_person_role()
        return self.async_show_form(
            step_id="people",
            data_schema=vol.Schema({vol.Required(CONF_PERSON_ENTITY): _entity(("person",))}),
        )

    async def async_step_person_role(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        people = dict(self.config_entry.options.get(CONF_PEOPLE) or {})
        current = {**roles.DEFAULT_ROLE, **people.get(self._person, {})}
        state = self.hass.states.get(self._person)
        name = state.name if state else self._person
        if user_input is not None:
            people[self._person] = {
                roles.CONF_CHILD: user_input.get(roles.CONF_CHILD, False),
                roles.CONF_AGE: user_input.get(roles.CONF_AGE),
                roles.CONF_ROLES: [r for r in roles.ROLES if r in user_input.get(roles.CONF_ROLES, [])],
                roles.CONF_INSTRUCTIONS: (user_input.get(roles.CONF_INSTRUCTIONS) or "").strip(),
                roles.CONF_CONTROL: user_input.get(roles.CONF_CONTROL, True),
            }
            return self.async_create_entry(data={**self.config_entry.options, CONF_PEOPLE: people})
        schema = vol.Schema(
            {
                vol.Required(roles.CONF_CHILD, default=current[roles.CONF_CHILD]): BooleanSelector(),
                vol.Optional(roles.CONF_AGE, description=_suggest(current[roles.CONF_AGE])): NumberSelector(
                    NumberSelectorConfig(min=2, max=18, step=1, mode=NumberSelectorMode.BOX)
                ),
                vol.Optional(roles.CONF_ROLES, default=current[roles.CONF_ROLES]): SelectSelector(
                    SelectSelectorConfig(
                        options=list(roles.ROLES), multiple=True, mode=SelectSelectorMode.LIST, translation_key="role"
                    )
                ),
                vol.Optional(roles.CONF_INSTRUCTIONS, description=_suggest(current[roles.CONF_INSTRUCTIONS])): TextSelector(
                    TextSelectorConfig(multiline=True)
                ),
                vol.Required(roles.CONF_CONTROL, default=current[roles.CONF_CONTROL]): BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="person_role", data_schema=schema, description_placeholders={"name": name})

    async def async_step_new_owner(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A new owner: forget every voice profile and every person's role."""
        if user_input is not None:
            if not user_input.get("confirm"):
                return self.async_abort(reason="nothing_changed")
            try:
                await new_owner.async_new_owner(self.hass, self.config_entry)
            except brain_link.BrainError:
                return self.async_abort(reason="brain_offline")
            return self.async_create_entry(data=dict(self.config_entry.options))
        return self.async_show_form(
            step_id="new_owner", data_schema=vol.Schema({vol.Required("confirm", default=False): BooleanSelector()})
        )

    # ------------------------------------------------------------ Recording "Hej huset"

    def _brain(self) -> brain_link.BrainLink | None:
        return self.hass.data.get(DOMAIN, {}).get(self.config_entry.entry_id, {}).get("brain")

    async def async_step_wake_word(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Record "Hej huset" on a Satellite1, for training the wake word on the Mac Studio."""
        brain = self._brain()
        if brain is None or not voice_id.enabled(self.config_entry):
            return self.async_abort(reason="wake_word_needs_brain")
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("delete"):
                try:
                    await brain.request("DELETE", f"/wakeword/samples?word={wakeword.WORD}")
                except brain_link.BrainError:
                    return self.async_abort(reason="brain_unreachable")
                return self.async_abort(reason="wake_word_deleted")
            if user_input.get("person") and user_input.get("satellite"):
                self._person = user_input["person"]
                self._satellite = user_input["satellite"]
                return await self.async_step_wake_word_record()
            errors["base"] = "wake_word_choose"
        try:
            summary = await brain.request("GET", f"/wakeword/samples?word={wakeword.WORD}")
        except brain_link.BrainError:
            return self.async_abort(reason="brain_unreachable")
        names = {s.entity_id.replace(".", "_"): s.name for s in self.hass.states.async_all("person")}
        return self.async_show_form(
            step_id="wake_word",
            data_schema=vol.Schema(
                {
                    vol.Optional("person"): EntitySelector(EntitySelectorConfig(domain="person")),
                    vol.Optional("satellite"): EntitySelector(EntitySelectorConfig(domain="assist_satellite")),
                    vol.Required("delete", default=False): BooleanSelector(),
                }
            ),
            description_placeholders={
                "recorded": wakeword.describe(summary, names),
                "folder": str(summary.get("folder", "")),
                "reject": ", ".join(wakeword.REJECT),
            },
            errors=errors,
        )

    async def async_step_wake_word_record(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._record_task is None:
            self._record_task = self.hass.async_create_task(
                wakeword.async_record(self.hass, self._satellite, self._person)
            )
        if not self._record_task.done():
            return self.async_show_progress(
                step_id="wake_word_record", progress_action="wake_word", progress_task=self._record_task
            )
        return self.async_show_progress_done(next_step_id="wake_word_done")

    async def async_step_wake_word_done(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        task, self._record_task = self._record_task, None
        recording = task.result() if task else wakeword.Recording(self._person)
        state = self.hass.states.get(self._person)
        placeholders = {
            "name": state.name if state else self._person,
            "positive": str(recording.done[wakeword.POSITIVE]),
            "negative": str(recording.done[wakeword.NEGATIVE]),
        }
        if recording.done[wakeword.POSITIVE] < wakeword.ENOUGH:
            return self.async_abort(reason="wake_word_too_few", description_placeholders=placeholders)
        return self.async_abort(reason="wake_word_recorded", description_placeholders=placeholders)

    # ------------------------------------------------------------ Satellite1 role

    async def async_step_role(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Who is in the room, and how the assistant should talk to them. Applies at once."""
        current = roles.role_settings(dict(self.config_entry.options))
        if user_input is not None:
            role = {
                roles.CONF_PERSON: (user_input.get(roles.CONF_PERSON) or "").strip(),
                roles.CONF_CHILD: user_input.get(roles.CONF_CHILD, False),
                roles.CONF_AGE: user_input.get(roles.CONF_AGE),
                roles.CONF_ROLES: [r for r in roles.ROLES if r in user_input.get(roles.CONF_ROLES, [])],
                roles.CONF_INSTRUCTIONS: (user_input.get(roles.CONF_INSTRUCTIONS) or "").strip(),
                roles.CONF_CONTROL: user_input.get(roles.CONF_CONTROL, True),
            }
            return self.async_create_entry(data={**self.config_entry.options, roles.CONF_ROLE: role})
        schema = vol.Schema(
            {
                vol.Optional(roles.CONF_PERSON, description=_suggest(current[roles.CONF_PERSON])): TextSelector(),
                vol.Required(roles.CONF_CHILD, default=current[roles.CONF_CHILD]): BooleanSelector(),
                vol.Optional(roles.CONF_AGE, description=_suggest(current[roles.CONF_AGE])): NumberSelector(
                    NumberSelectorConfig(min=2, max=18, step=1, mode=NumberSelectorMode.BOX)
                ),
                vol.Optional(roles.CONF_ROLES, default=current[roles.CONF_ROLES]): SelectSelector(
                    SelectSelectorConfig(
                        options=list(roles.ROLES), multiple=True, mode=SelectSelectorMode.LIST, translation_key="role"
                    )
                ),
                vol.Optional(roles.CONF_INSTRUCTIONS, description=_suggest(current[roles.CONF_INSTRUCTIONS])): TextSelector(
                    TextSelectorConfig(multiline=True)
                ),
                vol.Required(roles.CONF_CONTROL, default=current[roles.CONF_CONTROL]): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="role", data_schema=schema, description_placeholders={"name": self.config_entry.title}
        )

    # ------------------------------------------------------------ Satellite1 answers

    async def async_step_reply(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Where the answers are spoken: the room's ceiling speakers, a chosen speaker or the Satellite1."""
        options = self.config_entry.options
        reply, speaker = speakers.reply_settings(dict(options))
        errors: dict[str, str] = {}
        if user_input is not None:
            reply = user_input[CONF_REPLY]
            speaker = user_input.get(CONF_SPEAKER)
            if reply == REPLY_SPEAKER and not speaker:
                errors[CONF_SPEAKER] = "speaker_missing"
            else:
                new = {k: v for k, v in options.items() if k not in (CONF_REPLY, CONF_SPEAKER)}
                new[CONF_REPLY] = reply
                if reply == REPLY_SPEAKER:
                    new[CONF_SPEAKER] = speaker
                if reply != REPLY_SATELLITE:
                    speakers.check_pipelines(self.hass, speakers.assistant_entity_id(self.hass))
                return self.async_create_entry(data=new)
        device = device_for_mac(self.hass, self.config_entry.data[CONF_MAC])
        found = speakers.room_speaker(self.hass, device.area_id, skip_device=device.id) if device else None
        state = self.hass.states.get(found) if found else None
        room_speaker = state.name if state else "–"
        return self.async_show_form(
            step_id="reply",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_REPLY, default=reply): SelectSelector(
                        SelectSelectorConfig(options=list(REPLIES), mode=SelectSelectorMode.LIST, translation_key="reply")
                    ),
                    vol.Optional(CONF_SPEAKER, description=_suggest(speaker)): _entity(("media_player",)),
                }
            ),
            errors=errors,
            description_placeholders={"name": self.config_entry.title, "speaker": room_speaker},
        )

    # ------------------------------------------------------------ Satellite1

    async def async_step_satellite1(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Wake word, sensitivity, assistant and wake sound, read from and set on the device."""
        entities = satellite1.find_entities(self.hass, self.config_entry.data[CONF_MAC])
        values = satellite1.current_values(self.hass, entities)
        if not values:
            return self.async_abort(reason="satellite1_offline")
        if user_input is not None:
            await satellite1.async_apply(self.hass, entities, user_input)
            return self.async_create_entry(data=dict(self.config_entry.options))
        fields: dict[Any, Any] = {}
        for setting in (
            satellite1.SETTING_WAKE_WORD,
            satellite1.SETTING_WAKE_WORD_2,
            satellite1.SETTING_SENSITIVITY,
            satellite1.SETTING_PIPELINE,
        ):
            if setting in values:
                current, options = values[setting]
                fields[vol.Required(setting, default=current)] = SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                )
        if satellite1.SETTING_WAKE_SOUND in values:
            fields[vol.Required(satellite1.SETTING_WAKE_SOUND, default=values[satellite1.SETTING_WAKE_SOUND][0])] = BooleanSelector()
        return self.async_show_form(
            step_id="satellite1", data_schema=vol.Schema(fields), description_placeholders={"name": self.config_entry.title}
        )

    async def async_step_modules(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the module list."""
        if user_input is not None:
            return self.async_create_entry(data={**self.config_entry.options, **_clean(user_input)})
        current = self.config_entry.options.get(CONF_MODULES, DEFAULT_MODULES)
        companions = self.config_entry.options.get(CONF_COMPANIONS, True)
        return self.async_show_form(step_id="modules", data_schema=_schema(current, companions))

    # ------------------------------------------------------------ THEwallSwitch

    def _settings(self) -> dict[str, dict[str, dict[str, Any]]]:
        if self._ws is None:
            self._ws = {self._controller or "": deepcopy(self.config_entry.options.get(CONF_SLOTS, {}))}
        return self._ws

    def _slot_settings(self) -> dict[str, Any]:
        assert self._controller is not None and self._slot is not None
        return self._settings().get(self._controller, {}).get(str(self._slot), {})

    def _store(self, settings: dict[str, Any]) -> None:
        assert self._controller is not None and self._slot is not None
        self._settings().setdefault(self._controller, {})[str(self._slot)] = settings

    def _text(self, key: str) -> str:
        language = (self.hass.config.language or "en").split("-")[0]
        return MENU_TEXT.get(language, MENU_TEXT["en"])[key]

    async def async_step_wallswitch(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """This entry's controller."""
        device = device_for_mac(self.hass, self.config_entry.data[CONF_MAC])
        if device is None or device.id not in async_find_controllers(self.hass):
            return self.async_abort(reason="no_wallswitch")
        self._controller = device.id
        return await self.async_step_ws_slots()

    async def async_step_ws_slots(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The modules on the controller: one menu entry per module."""
        slots = {s: info for (c, s), info in async_find_slots(self.hass).items() if c == self._controller}
        stored = self._settings().get(self._controller or "", {})
        menu: dict[str, str] = {}
        for slot in range(1, NUM_SLOTS + 1):
            info = slots.get(slot)
            mtype = module_type(self.hass, info) if info else None
            settings = stored.get(str(slot))
            if mtype not in (MODULE_KNOB, MODULE_TOGGLE) and not settings:
                continue
            label_type = mtype if mtype in (MODULE_KNOB, MODULE_TOGGLE) else self._text("gone")
            name = settings.get("name") if settings else self._text("not_set")
            menu[f"ws_slot_{slot}"] = f"{slot_address(slot)} · {label_type} · {name}"
        if not menu:
            return self.async_abort(reason="no_modules")
        menu["ws_save"] = self._text("save")
        return self.async_show_menu(step_id="ws_slots", menu_options=menu)

    async def async_step_ws_save(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Store the THEwallSwitch settings."""
        slots = self._settings().get(self._controller or "", {})
        return self.async_create_entry(data={**self.config_entry.options, CONF_SLOTS: slots})

    async def _open_slot(self, slot: int) -> ConfigFlowResult:
        self._slot = slot
        info = async_find_slots(self.hass).get((self._controller or "", slot))
        mtype = module_type(self.hass, info) if info else None
        stored_type = self._slot_settings().get("type")
        if mtype == MODULE_TOGGLE or (mtype not in (MODULE_KNOB, MODULE_TOGGLE) and stored_type == "toggle"):
            return await self.async_step_ws_toggle()
        return await self.async_step_ws_knob()

    # THEsmartKnob ----------------------------------------------------------

    async def async_step_ws_knob(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Name, room, what turning does and what turning while pressed does."""
        current = self._slot_settings() if self._slot_settings().get("type") == "knob" else {}
        if user_input is not None:
            self._draft = {"type": "knob", **user_input}
            return await self.async_step_ws_knob_targets()
        schema = vol.Schema(
            {
                vol.Required("name", default=current.get("name") or f"THEsmartKnob {slot_address(self._slot or 1)}"): TextSelector(),
                vol.Optional("area", description=_suggest(current.get("area"))): AreaSelector(),
                vol.Required("category", default=current.get("category", "light")): _select(list(KNOB_CATEGORIES), "knob_category"),
                vol.Required("held_category", default=current.get("held_category", HELD_NONE)): _select([HELD_NONE, *KNOB_CATEGORIES], "held_category"),
                vol.Required("step", default=current.get("step", DEFAULT_STEP)): _select(list(STEP_SIZES), "step_size"),
                vol.Required("invert", default=current.get("invert", False)): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="ws_knob", data_schema=schema, description_placeholders={"address": slot_address(self._slot or 1)}
        )

    async def async_step_ws_knob_targets(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The entities the knob controls."""
        current = self._slot_settings()
        fields: dict[Any, Any] = {}
        for key, cat_key in (("entity", "category"), ("held_entity", "held_category")):
            domains = KNOB_CATEGORIES.get(self._draft.get(cat_key, HELD_NONE), ())
            if domains:
                fields[vol.Required(key, description=_suggest(current.get(key)))] = _entity(domains)
        if user_input is not None or not fields:
            self._store({**self._draft, **(user_input or {})})
            return await self.async_step_ws_slots()
        return self.async_show_form(step_id="ws_knob_targets", data_schema=vol.Schema(fields))

    # THEtoggleSwitches -----------------------------------------------------

    async def async_step_ws_toggle(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Room, and name and category per toggle."""
        current = self._slot_settings() if self._slot_settings().get("type") == "toggle" else {}
        toggles = current.get("toggles", [{}, {}])
        if user_input is not None:
            self._draft = {"type": "toggle", **user_input}
            return await self.async_step_ws_toggle_targets()
        fields: dict[Any, Any] = {
            vol.Required("name", default=current.get("name") or f"THEtoggleSwitches {slot_address(self._slot or 1)}"): TextSelector(),
            vol.Optional("area", description=_suggest(current.get("area"))): AreaSelector(),
        }
        for t in (1, 2):
            old = toggles[t - 1] if len(toggles) >= t else {}
            fields[vol.Required(f"t{t}_name", default=old.get("name") or f"Toggle {t}")] = TextSelector()
            fields[vol.Required(f"t{t}_category", default=old.get("category", "on_off"))] = _select(list(TOGGLE_CATEGORIES), "toggle_category")
            fields[vol.Required(f"t{t}_mode", default=old.get("mode", "position"))] = _select(["position", "flip"], "toggle_mode")
        return self.async_show_form(
            step_id="ws_toggle", data_schema=vol.Schema(fields), description_placeholders={"address": slot_address(self._slot or 1)}
        )

    async def async_step_ws_toggle_targets(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The entities and values per toggle, depending on the category."""
        current = self._slot_settings()
        old_toggles = current.get("toggles", [{}, {}]) if current.get("type") == "toggle" else [{}, {}]
        fields: dict[Any, Any] = {}
        for t in (1, 2):
            category = self._draft[f"t{t}_category"]
            old = old_toggles[t - 1] if len(old_toggles) >= t else {}
            if old.get("category") != category:
                old = {}
            domains = TOGGLE_CATEGORIES[category]
            if not domains:
                continue
            fields[vol.Required(f"t{t}_entity", description=_suggest(old.get("entity")))] = _entity(domains)
            if category == "scene":
                fields[vol.Required(f"t{t}_entity_b", description=_suggest(old.get("entity_b")))] = _entity(domains)
            elif category == "house_mode":
                fields[vol.Required(f"t{t}_option_l1", default=old.get("option_l1", ""))] = TextSelector()
                fields[vol.Required(f"t{t}_option_l2", default=old.get("option_l2", ""))] = TextSelector()
            elif category == "light":
                fields[vol.Optional(f"t{t}_brightness", description=_suggest(old.get("brightness")))] = _percent(1)
                fields[vol.Optional(f"t{t}_color_temp", description=_suggest(old.get("color_temp")))] = NumberSelector(
                    NumberSelectorConfig(min=2000, max=6500, step=50, unit_of_measurement="K", mode=NumberSelectorMode.BOX)
                )
            elif category == "fan":
                fields[vol.Required(f"t{t}_high", default=old.get("high", 100))] = _percent()
                fields[vol.Required(f"t{t}_normal", default=old.get("normal", 40))] = _percent()
        if user_input is not None or not fields:
            values = user_input or {}
            toggles = []
            for t in (1, 2):
                toggle = {
                    "name": self._draft[f"t{t}_name"],
                    "category": self._draft[f"t{t}_category"],
                    "mode": self._draft[f"t{t}_mode"],
                }
                prefix = f"t{t}_"
                toggle.update({k[len(prefix):]: v for k, v in values.items() if k.startswith(prefix)})
                toggles.append(toggle)
            self._store(
                {"type": "toggle", "name": self._draft["name"], "area": self._draft.get("area"), "toggles": toggles}
            )
            return await self.async_step_ws_slots()
        return self.async_show_form(step_id="ws_toggle_targets", data_schema=vol.Schema(fields))


def _make_slot_step(slot: int):
    async def step(self: TheSmartHomeOptionsFlow, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._open_slot(slot)

    step.__name__ = f"async_step_ws_slot_{slot}"
    return step


for _slot in range(1, NUM_SLOTS + 1):
    setattr(TheSmartHomeOptionsFlow, f"async_step_ws_slot_{_slot}", _make_slot_step(_slot))
