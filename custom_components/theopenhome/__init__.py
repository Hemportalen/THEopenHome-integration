"""The THEopenHome integration.

Installs and updates the THEopenHome packages, blueprints, themes and voice
commands in Home Assistant's config folder, creates the labels the packages
look for, and tells the user through repairs when a restart or a value in
secrets.yaml is needed.
"""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import label_registry as lr
from homeassistant.helpers.check_config import async_check_ha_config_file

from .const import (
    ALL_MODULES,
    CONF_MODULES,
    DEFAULT_MODULES,
    DOMAIN,
    ISSUE_CONFIG,
    ISSUE_INVALID,
    ISSUE_RESTART,
    ISSUE_SECRETS,
    LABELS,
    PAYLOAD_DIR,
    REQUIRED_MODULES,
)
from .installer import SyncResult, restore_backup, sync
from .wallswitch import WallSwitchManager

_LOGGER = logging.getLogger(__name__)


def selected_modules(entry: ConfigEntry) -> list[str]:
    """Return the modules to install: the required ones plus the user's choice."""
    chosen = entry.options.get(CONF_MODULES, DEFAULT_MODULES)
    return [m for m in ALL_MODULES if m in REQUIRED_MODULES or m in chosen]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up THEopenHome from a config entry."""
    modules = selected_modules(entry)
    config_dir = Path(hass.config.config_dir)
    result: SyncResult = await hass.async_add_executor_job(
        sync, config_dir, PAYLOAD_DIR, modules, ALL_MODULES
    )
    _LOGGER.info(
        "THEopenHome: %d added, %d updated, %d removed",
        len(result.added),
        len(result.updated),
        len(result.removed),
    )

    if result.changed:
        await _async_check_config(hass, config_dir, result)

    _ensure_labels(hass, modules)
    _update_issues(hass, result)

    manager = WallSwitchManager(hass, entry)
    await manager.async_start()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {"modules": modules, "wallswitch": manager}

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry. There are no platforms to unload."""
    data = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    if data:
        data["wallswitch"].async_stop()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clean up issues when the integration is removed.

    The installed files are left in place, so the house keeps working.
    Delete /config/packages/theopenhome by hand to remove them.
    """
    for issue in (ISSUE_RESTART, ISSUE_SECRETS, ISSUE_CONFIG, ISSUE_INVALID):
        ir.async_delete_issue(hass, DOMAIN, issue)


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload when the user changes the modules; THEwallSwitch settings apply at once."""
    data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if data and data["modules"] == selected_modules(entry):
        data["wallswitch"].refresh()
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def _async_check_config(
    hass: HomeAssistant, config_dir: Path, result: SyncResult
) -> None:
    """Check the configuration; restore configuration.yaml if our change broke it."""
    try:
        res = await async_check_ha_config_file(hass)
    except Exception:  # noqa: BLE001 - a failed check must never stop setup
        _LOGGER.exception("THEopenHome could not check the configuration")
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
    _LOGGER.warning("THEopenHome configuration check failed:\n%s", errors)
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
                "THEopenHome could not create the label %s: the name is taken", label_id
            )
            continue
        if label.label_id != label_id:
            _LOGGER.warning(
                "THEopenHome created label %s, expected the ID %s",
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
