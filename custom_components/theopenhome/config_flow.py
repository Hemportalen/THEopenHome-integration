"""Config flow for THEopenHome."""

from __future__ import annotations

from copy import deepcopy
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
    AreaSelector,
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .const import CONF_MODULES, DEFAULT_MODULES, DOMAIN, OPTIONAL_MODULES, TITLE
from .wallswitch import (
    CONF_WALLSWITCH,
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
    get_settings,
    module_type,
    slot_address,
)

# Labels built at run time (menu entries name real modules, so they cannot
# come from strings.json).
MENU_TEXT = {
    "en": {"save": "Save and close", "not_set": "not set up", "gone": "not found"},
    "sv": {"save": "Spara och stäng", "not_set": "inte inställd", "gone": "hittas inte"},
}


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


class TheOpenHomeOptionsFlow(OptionsFlow):
    """Change the installed modules, or set up the THEwallSwitch modules."""

    def __init__(self) -> None:
        self._ws: dict[str, dict[str, dict[str, Any]]] | None = None
        self._controller: str | None = None
        self._slot: int | None = None
        self._draft: dict[str, Any] = {}

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose what to change."""
        return self.async_show_menu(step_id="init", menu_options=["modules", "wallswitch"])

    async def async_step_modules(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the module list."""
        if user_input is not None:
            return self.async_create_entry(data={**self.config_entry.options, **_clean(user_input)})
        current = self.config_entry.options.get(CONF_MODULES, DEFAULT_MODULES)
        return self.async_show_form(step_id="modules", data_schema=_schema(current))

    # ------------------------------------------------------------ THEwallSwitch

    def _settings(self) -> dict[str, dict[str, dict[str, Any]]]:
        if self._ws is None:
            self._ws = deepcopy(get_settings(self.config_entry))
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
        """Choose the controller (only asked when there is more than one)."""
        controllers = async_find_controllers(self.hass)
        if not controllers:
            return self.async_abort(reason="no_wallswitch")
        if user_input is not None:
            self._controller = user_input["controller"]
            return await self.async_step_ws_slots()
        if len(controllers) == 1:
            self._controller = next(iter(controllers))
            return await self.async_step_ws_slots()
        return self.async_show_form(
            step_id="wallswitch",
            data_schema=vol.Schema(
                {
                    vol.Required("controller"): SelectSelector(
                        SelectSelectorConfig(
                            options=[{"value": k, "label": v} for k, v in controllers.items()],
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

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
        return self.async_create_entry(data={**self.config_entry.options, CONF_WALLSWITCH: self._settings()})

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
    async def step(self: TheOpenHomeOptionsFlow, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._open_slot(slot)

    step.__name__ = f"async_step_ws_slot_{slot}"
    return step


for _slot in range(1, NUM_SLOTS + 1):
    setattr(TheOpenHomeOptionsFlow, f"async_step_ws_slot_{_slot}", _make_slot_step(_slot))
