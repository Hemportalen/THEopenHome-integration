"""The THEsmartHome integration.

Installs and updates the THEsmartHome packages, blueprints, themes and voice
commands in Home Assistant's config folder, creates the labels the packages
look for, and tells the user through repairs when a restart or a value in
secrets.yaml is needed.

There is one config entry for the house (the packages and modules) and one
per THEsmartHome device (see devices.py), each with its own row and
Reconfigure under Settings > Devices & services > THEsmartHome. The wall
panels (THEhomePanel) and THEtv are devices too; their code is in panels/.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
import logging
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import label_registry as lr
from homeassistant.helpers.check_config import async_check_ha_config_file
from homeassistant.helpers.start import async_at_started
import voluptuous as vol

from . import colab, companions, get_to_know, new_owner, voice_id, weather_station
from .brain_link import BrainError, BrainLink
from .const import (
    ALL_MODULES,
    BRAIN_OPTIONS,
    BUNDLED_INTEGRATIONS,
    CONF_COMPANIONS,
    CONF_BRAIN_URL,
    CONF_APPLY,
    CONF_AREA,
    CONF_MAC,
    CONF_MODULES,
    CONF_NAME,
    CONF_SLOTS,
    DEFAULT_MODULES,
    DOMAIN,
    HOUSE_UNIQUE_ID,
    ISSUE_CONFIG,
    ISSUE_INVALID,
    ISSUE_RESTART,
    ISSUE_SECRETS,
    KIND_HOUSE,
    KIND_WALLSWITCH,
    KIND_WEATHER,
    LABELS,
    PAYLOAD_DIR,
    REQUIRED_MODULES,
    SERVICE_ANSWER,
)
from . import panel_api, panels, rename
from .panels import migrate as panels_migrate
from .panels.const import PANEL_KINDS
from .installer import SyncResult, restore_backup, sync
from .timers import Timers
from .devices import async_apply_name_and_area, async_link_device, device_for_mac, entry_kind
from .wallswitch import CONF_WALLSWITCH, WallSwitchManager, legacy_settings

DATA_MANAGER = "wallswitch_manager"
HOUSE_PLATFORMS = [Platform.BUTTON, Platform.CONVERSATION, Platform.SENSOR, Platform.STT]
DATA_USERS = "manager_users"

_LOGGER = logging.getLogger(__name__)


def selected_modules(entry: ConfigEntry) -> list[str]:
    """Return the modules to install: the required ones plus the user's choice."""
    chosen = entry.options.get(CONF_MODULES, DEFAULT_MODULES)
    return [m for m in ALL_MODULES if m in REQUIRED_MODULES or m in chosen]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the house or one device."""
    # An entry moved from THEopenHome takes over its old entry's devices and entities first.
    await rename.async_take_over(hass, entry)
    # What the wall panels do with THEsmartHome (Satellite1, roles), see panel_api.
    panel_api.async_setup(hass)
    await _async_start_manager(hass, entry)
    if entry_kind(entry) == KIND_HOUSE:
        return await _async_setup_house(hass, entry)
    if entry_kind(entry) in PANEL_KINDS:
        return await panels.async_setup_panel_entry(hass, entry)
    return await _async_setup_device(hass, entry)


async def _async_setup_house(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Install the packages, labels and repairs."""
    if entry.unique_id is None:
        hass.config_entries.async_update_entry(entry, unique_id=HOUSE_UNIQUE_ID)
    modules = selected_modules(entry)
    config_dir = Path(hass.config.config_dir)
    with_companions = entry.options.get(CONF_COMPANIONS, True)
    integrations = [d for d, module in BUNDLED_INTEGRATIONS.items() if with_companions and module in modules]
    result: SyncResult = await hass.async_add_executor_job(
        partial(sync, config_dir, PAYLOAD_DIR, modules, ALL_MODULES, integrations=integrations)
    )
    _LOGGER.info(
        "THEsmartHome: %d added, %d updated, %d removed",
        len(result.added),
        len(result.updated),
        len(result.removed),
    )

    if result.changed:
        await _async_check_config(hass, config_dir, result)

    _ensure_labels(hass, modules)
    _update_issues(hass, result)
    # Panels and TVs from THEhomeDisplay, the integration they had before, become THEsmartHome's.
    await panels_migrate.async_migrate(hass)
    await rename.async_clean_up(hass)
    await _async_move_wallswitch_settings(hass, entry)

    hass.data[DOMAIN][entry.entry_id] = {"modules": modules, "brain_options": _brain_options(entry)}
    if entry.options.get(CONF_BRAIN_URL):
        brain = BrainLink(hass, entry)
        hass.data[DOMAIN][entry.entry_id]["brain"] = brain
        await brain.async_start()
        entry.async_on_unload(brain.async_stop)
    _register_services(hass)
    new_owner.register(hass)
    get_to_know.register(hass)
    colab.register(hass)
    wake_word = get_to_know.optimizer(hass)
    entry.async_on_unload(wake_word.stop)
    hass.async_create_task(wake_word.resume())
    entry.async_on_unload(Timers(hass).start())
    await hass.config_entries.async_forward_entry_setups(entry, HOUSE_PLATFORMS)
    await voice_id.async_sync_pipelines(hass, entry)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    if with_companions:

        @callback
        def _at_started(_hass: HomeAssistant) -> None:
            # A plain lambda would be run in a worker thread, away from the event loop.
            _start_companions(hass, entry)

        entry.async_on_unload(async_at_started(hass, _at_started))
    return True


def _start_companions(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Met.no, ESPHome Device Builder and Music Assistant, in the background once Home Assistant runs."""
    entry.async_create_background_task(hass, companions.async_run(hass, entry), "thesmarthome_companions")


def _brain_options(entry: ConfigEntry) -> dict:
    return {k: entry.options.get(k) for k in (*BRAIN_OPTIONS, CONF_COMPANIONS)}


def _register_services(hass: HomeAssistant) -> None:
    """thesmarthome.suggestion_answer: Gör det / Inte nu, from the panels."""
    if hass.services.has_service(DOMAIN, SERVICE_ANSWER):
        return

    async def answer(call: ServiceCall) -> None:
        brain = next(
            (d["brain"] for d in hass.data.get(DOMAIN, {}).values() if isinstance(d, dict) and d.get("brain")), None
        )
        if brain is None:
            raise HomeAssistantError("THEsmartHome's brain is not set up")
        try:
            await brain.async_answer(call.data["id"], call.data["answer"])
        except BrainError as err:
            raise HomeAssistantError(str(err)) from err

    hass.services.async_register(
        DOMAIN,
        SERVICE_ANSWER,
        answer,
        schema=vol.Schema({vol.Required("id"): str, vol.Required("answer"): vol.In(["accept", "dismiss"])}),
    )


async def _async_setup_device(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """One device (a THEwallSwitch or a Satellite1): its row, name and room."""
    if entry_kind(entry) == KIND_WEATHER:
        # The station belongs to its own integration; THEsmartHome only labels its sensors.
        weather_station.async_setup(hass, entry)
        hass.data[DOMAIN][entry.entry_id] = {}
        return True
    async_link_device(hass, entry)
    if entry.data.get(CONF_APPLY):
        _apply_once(hass, entry)
    hass.data[DOMAIN][entry.entry_id] = {}
    if entry_kind(entry) == KIND_WALLSWITCH:
        entry.async_on_unload(entry.add_update_listener(_async_device_updated))
        _manager(hass).refresh()
    return True


@callback
def _apply_once(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Give the device the name and room from the flow, once.

    Later changes on the device page win. If ESPHome has not added the device
    yet, wait for it.
    """
    mac = entry.data[CONF_MAC]

    @callback
    def _try(_event: Event | None = None) -> None:
        device = device_for_mac(hass, mac)
        if device is None or not device.identifiers:
            return
        async_apply_name_and_area(hass, mac, entry.data.get(CONF_NAME), entry.data.get(CONF_AREA))
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_APPLY: False})
        if unsub[0] is not None:
            unsub[0]()
            unsub[0] = None

    unsub: list[Callable[[], None] | None] = [None]
    unsub[0] = hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, _try)
    entry.async_on_unload(lambda: unsub[0]() if unsub[0] else None)
    _try()


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry: the house (the assistant), a panel or a THEtv."""
    if entry_kind(entry) == KIND_HOUSE and not await hass.config_entries.async_unload_platforms(entry, HOUSE_PLATFORMS):
        return False
    if entry_kind(entry) in PANEL_KINDS and not await panels.async_unload_panel_entry(hass, entry):
        return False
    hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    _stop_manager(hass, entry)
    return True


async def _async_start_manager(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """One manager runs the THEwallSwitch actions while any entry is loaded."""
    data = hass.data.setdefault(DOMAIN, {})
    users: set[str] = data.setdefault(DATA_USERS, set())
    users.add(entry.entry_id)
    if DATA_MANAGER not in data:
        manager = WallSwitchManager(hass)
        data[DATA_MANAGER] = manager
        await manager.async_start()


def _stop_manager(hass: HomeAssistant, entry: ConfigEntry) -> None:
    data = hass.data.get(DOMAIN, {})
    users: set[str] = data.get(DATA_USERS, set())
    users.discard(entry.entry_id)
    if not users and DATA_MANAGER in data:
        data.pop(DATA_MANAGER).async_stop()
    elif DATA_MANAGER in data:
        data[DATA_MANAGER].refresh()


def _manager(hass: HomeAssistant) -> WallSwitchManager:
    return hass.data[DOMAIN][DATA_MANAGER]


async def _async_device_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """New module settings apply at once."""
    if DATA_MANAGER in hass.data.get(DOMAIN, {}):
        _manager(hass).refresh()


async def _async_move_wallswitch_settings(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Version 0.2 kept every controller's settings on the house entry.

    Give each controller its own entry with those settings, then drop them
    from the house entry.
    """
    old = legacy_settings(entry)
    if not old:
        return
    dev_reg = dr.async_get(hass)
    kept: dict = {}
    for device_id, slots in old.items():
        device = dev_reg.async_get(device_id)
        mac = next(
            (value for kind, value in device.connections if kind == dr.CONNECTION_NETWORK_MAC), None
        ) if device else None
        if mac is None:
            _LOGGER.warning("THEsmartHome: THEwallSwitch %s has no MAC address; its settings stay on the house entry", device_id)
            kept[device_id] = slots
            continue
        await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "add_device"},
            data={
                "kind": KIND_WALLSWITCH,
                CONF_MAC: dr.format_mac(mac),
                CONF_NAME: device.name_by_user or device.name or "THEwallSwitch",
                CONF_SLOTS: slots,
            },
        )
    options = {k: v for k, v in entry.options.items() if k != CONF_WALLSWITCH}
    if kept:
        options[CONF_WALLSWITCH] = kept
    hass.config_entries.async_update_entry(entry, options=options)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clean up issues when the house entry is removed.

    The installed files are left in place, so the house keeps working.
    Delete /config/packages/thesmarthome by hand to remove them.
    """
    if entry_kind(entry) == KIND_WEATHER:
        weather_station.async_clear(hass)
    if entry_kind(entry) in PANEL_KINDS:
        await panels.async_remove_panel_entry(hass, entry)
    if entry_kind(entry) != KIND_HOUSE:
        return
    for issue in (ISSUE_RESTART, ISSUE_SECRETS, ISSUE_CONFIG, ISSUE_INVALID):
        ir.async_delete_issue(hass, DOMAIN, issue)


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the house when the user changes the modules."""
    data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if data and data["modules"] == selected_modules(entry) and data.get("brain_options") == _brain_options(entry):
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def _async_check_config(
    hass: HomeAssistant, config_dir: Path, result: SyncResult
) -> None:
    """Check the configuration; restore configuration.yaml if our change broke it."""
    try:
        res = await async_check_ha_config_file(hass)
    except Exception:  # noqa: BLE001 - a failed check must never stop setup
        _LOGGER.exception("THEsmartHome could not check the configuration")
        return
    if not res.errors:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_INVALID)
        return

    errors = "\n".join(f"- {err.message}" for err in res.errors)
    restored = ""
    if result.backup:
        await hass.async_add_executor_job(restore_backup, config_dir, result.backup)
        result.config_changed = False
        restored = result.backup
    _LOGGER.warning("THEsmartHome configuration check failed:\n%s", errors)
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_INVALID,
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key="restored" if restored else ISSUE_INVALID,
        translation_placeholders={"errors": errors, "backup": restored},
    )


def _ensure_labels(hass: HomeAssistant, modules: list[str]) -> None:
    """Create the labels the selected packages look for, if they are missing."""
    registry = lr.async_get(hass)
    for label_id, spec in LABELS.items():
        if not set(spec["modules"]) & set(modules):
            continue
        if registry.async_get_label(label_id) is not None:
            continue
        try:
            label = registry.async_create(
                str(spec["name"]),
                icon=str(spec["icon"]),
                description=str(spec["description"]),
            )
        except ValueError:
            # A label with the same name but another ID exists; leave it alone.
            _LOGGER.warning(
                "THEsmartHome could not create the label %s: the name is taken", label_id
            )
            continue
        if label.label_id != label_id:
            _LOGGER.warning(
                "THEsmartHome created label %s, expected the ID %s",
                label.label_id,
                label_id,
            )


def _update_issues(hass: HomeAssistant, result: SyncResult) -> None:
    """Show or clear the repairs the user needs to act on."""
    if result.changed:
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_RESTART,
            is_fixable=True,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_RESTART,
            translation_placeholders={
                "added": str(len(result.added)),
                "updated": str(len(result.updated)),
                "removed": str(len(result.removed)),
            },
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_RESTART)

    if result.missing_secrets:
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_SECRETS,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_SECRETS,
            translation_placeholders={"keys": ", ".join(result.missing_secrets)},
        )

    if result.manual_includes:
        lines = "\n".join(
            f"{parent}:\n  {child}: {value}" for parent, child, value in result.manual_includes
        )
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_CONFIG,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_CONFIG,
            translation_placeholders={"lines": lines},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_CONFIG)
