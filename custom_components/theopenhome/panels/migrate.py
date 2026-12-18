"""Panels and TVs from THEhomeDisplay become THEopenHome's.

Up to THEopenHome 0.12 the wall panels and THEtv were their own integration,
THEhomeDisplay (domain theopenhome_panels), copied into custom_components by
THEopenHome. Now they are part of THEopenHome. The move takes one restart:

1. The first start with this version removes custom_components/theopenhome_panels
   and asks for a restart. THEhomeDisplay keeps serving the panels until then.
2. On the next start THEhomeDisplay is gone. Each of its config entries gets a
   THEopenHome entry with the same data (kind "panel" or "tv"), and that entry
   takes over the old one's devices and entities, with their entity IDs, names,
   rooms and history, before the old entry is removed.

The panels' settings (house, rooms, PIN, house code) and the TVs' power codes
are stored under the same key as before, so they are simply there. A TV keeps
its login: removing the old entry does not run THEhomeDisplay's own clean-up.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import shutil
from typing import Any

from homeassistant.config_entries import SOURCE_IGNORE, ConfigEntry
from homeassistant.const import ATTR_RESTORED
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .const import CONF_KIND, ENTRY_DOMAIN, KIND_PANEL

_LOGGER = logging.getLogger(__name__)

OLD_DOMAIN = "theopenhome_panels"
SOURCE_MIGRATE = "migrate"
CONF_MIGRATED_FROM = "migrated_from"
ISSUE_RESTART = "panels_restart"
OWNER = "@Hemportalen"


def remove_old_integration(config_dir: Path) -> bool:
    """Remove custom_components/theopenhome_panels if it is THEhomeDisplay. True if it was there."""
    folder = config_dir / "custom_components" / OLD_DOMAIN
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if manifest.get("domain") != OLD_DOMAIN or OWNER not in manifest.get("codeowners", []):
        return False
    shutil.rmtree(folder, ignore_errors=True)
    return True


async def async_migrate(hass: HomeAssistant) -> None:
    """Called when the house is set up: step 1 or step 2 above, whichever is due."""
    was_there = await hass.async_add_executor_job(remove_old_integration, Path(hass.config.config_dir))
    if was_there or OLD_DOMAIN in hass.config.components:
        # THEhomeDisplay was loaded with this start; the panels move on the next one.
        if hass.config_entries.async_entries(OLD_DOMAIN):
            ir.async_create_issue(
                hass,
                ENTRY_DOMAIN,
                ISSUE_RESTART,
                is_fixable=True,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_RESTART,
            )
        return
    ir.async_delete_issue(hass, ENTRY_DOMAIN, ISSUE_RESTART)
    old = hass.config_entries.async_entries(OLD_DOMAIN)
    for entry in old:
        if entry.source == SOURCE_IGNORE:
            await hass.config_entries.async_remove(entry.entry_id)
            continue
        await hass.config_entries.flow.async_init(
            ENTRY_DOMAIN,
            context={"source": SOURCE_MIGRATE},
            data={
                "title": entry.title,
                "unique_id": entry.unique_id,
                "data": {**entry.data, CONF_KIND: entry.data.get(CONF_KIND) or KIND_PANEL, CONF_MIGRATED_FROM: entry.entry_id},
                "options": dict(entry.options),
            },
        )
    if old:
        # Home Assistant's own repair for an integration that is gone.
        ir.async_delete_issue(hass, "homeassistant", f"integration_not_found.{OLD_DOMAIN}")
        _LOGGER.info("THEopenHome: %d panels and TVs moved from THEhomeDisplay", len(old))


def migrate_flow_args(data: dict[str, Any]) -> dict[str, Any]:
    """async_create_entry's arguments for the entry made by async_migrate."""
    return {"title": data["title"], "data": data["data"], "options": data.get("options") or {}}


async def async_take_over(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Before the new entry's devices and entities are set up: take the old entry's."""
    old_id = entry.data.get(CONF_MIGRATED_FROM)
    if not old_id:
        return
    _move_registries(hass, old_id, entry)
    if (old := hass.config_entries.async_get_entry(old_id)) is not None:
        await hass.config_entries.async_remove(old.entry_id)
    hass.config_entries.async_update_entry(
        entry, data={k: v for k, v in entry.data.items() if k != CONF_MIGRATED_FROM}
    )


@callback
def _move_registries(hass: HomeAssistant, old_id: str, entry: ConfigEntry) -> None:
    # Entities first: taking the old entry off a device removes its entities still on it.
    entities = er.async_get(hass)
    for item in er.async_entries_for_config_entry(entities, old_id):
        state = hass.states.get(item.entity_id)
        if state is not None and state.attributes.get(ATTR_RESTORED):
            # "Unavailable" written by Home Assistant for an entity nobody provides.
            hass.states.async_remove(item.entity_id)
        try:
            entities.async_update_entity_platform(
                item.entity_id, ENTRY_DOMAIN, new_config_entry_id=entry.entry_id
            )
        except ValueError:
            _LOGGER.warning("THEopenHome could not move %s from THEhomeDisplay", item.entity_id)
    devices = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(devices, old_id):
        devices.async_update_device(device.id, add_config_entry_id=entry.entry_id)
        devices.async_update_device(device.id, remove_config_entry_id=old_id)

