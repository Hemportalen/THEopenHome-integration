"""Panels and TVs from THEhomeDisplay become THEsmartHome's.

Up to version 0.12 the wall panels and THEtv were their own integration,
THEhomeDisplay (domain theopenhome_panels), copied into custom_components by
THEopenHome, as it was called then. Now they are part of THEsmartHome. The move takes one restart:

1. The first start with this version removes custom_components/theopenhome_panels
   and asks for a restart. THEhomeDisplay keeps serving the panels until then.
2. On the next start THEhomeDisplay is gone. Each of its config entries gets a
   THEsmartHome entry with the same data (kind "panel" or "tv"), and that entry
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
from homeassistant.core import HomeAssistant, callback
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
        _LOGGER.info("THEsmartHome: %d panels and TVs moved from THEhomeDisplay", len(old))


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
    # The same as for an entry from THEopenHome: the entities and devices, with their
    # identifiers in THEsmartHome's names (THEhomeDisplay's were theopenhome_panels).
    from ..rename import move_registries  # noqa: PLC0415

    move_registries(hass, old_id, entry)
