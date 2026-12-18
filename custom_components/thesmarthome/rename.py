"""THEopenHome becomes THEsmartHome.

Up to version 0.13 the integration was called THEopenHome (domain theopenhome).
THEsmartHome is a new domain, so Home Assistant sees it as a new integration.
After it is downloaded, Settings > Devices & services > Add integration >
THEsmartHome finds the old setup and moves it, in one go:

1. THEopenHome's entries are unloaded and custom_components/theopenhome is
   removed (only if it is ours).
2. Files: the stored settings (.storage/theopenhome*) are copied to their new
   names, THEopenHome's packages, themes, blueprints, ESPHome files and voice
   commands are removed (the house entry installs THEsmartHome's), and the user's
   own files that name them (automations, scripts, scenes, dashboards, secrets,
   ESPHome devices) are rewritten, each after a backup.
3. Entities defined in YAML by the packages (helpers, templates, automations,
   scripts) get their new unique IDs and entity IDs, so their history follows.
   Labels get their new IDs with the same entities, devices and areas on them.
   Voice assistants that use THEopenHome's agent or speech-to-text use the new
   entity IDs.
4. Every THEopenHome entry gets a THEsmartHome entry with the same data and
   options. When that entry is set up it takes over the old entry's devices and
   entities (with their names, rooms and history; IDs that say theopenhome get
   thesmarthome) and the old entry is removed.
5. A repair asks for a restart, which loads THEsmartHome's packages.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import shutil
from typing import Any

from homeassistant.config_entries import SOURCE_IGNORE, ConfigEntry, ConfigEntryState
from homeassistant.const import ATTR_RESTORED
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import label_registry as lr

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

OLD_DOMAIN = "theopenhome"
OLD = "theopenhome"
NEW = "thesmarthome"
OWNER = "@Hemportalen"
SOURCE_RENAME = "rename"
CONF_RENAMED_FROM = "renamed_from"
ISSUE_RESTART = "renamed_restart"

# THEopenHome's own folders in the config folder. The house entry installs THEsmartHome's.
OLD_DIRS = (
    "packages/theopenhome",
    "themes/theopenhome",
    "blueprints/automation/theopenhome",
    "blueprints/script/theopenhome",
    "esphome/theopenhome",
)
OLD_SENTENCES = "custom_sentences"
# The user's own files that can name THEopenHome's entities, actions, blueprints and secrets.
USER_FILES = ("automations.yaml", "scripts.yaml", "scenes.yaml", "configuration.yaml", "secrets.yaml")
USER_GLOBS = (".storage/lovelace*", "esphome/*.yaml")
PIPELINE_FIELDS = ("conversation_engine", "stt_engine", "tts_engine", "wake_word_entity")


def renamed(text: str) -> str:
    """The same text with THEsmartHome's name in place of THEopenHome's."""
    return text.replace("THEopenHome", "THEsmartHome").replace(OLD, NEW).replace("THEOPENHOME", "THESMARTHOME")


def has_old_name(text: str | None) -> bool:
    return bool(text) and OLD in text.lower()


@callback
def old_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """THEopenHome's config entries, also when the integration itself is gone."""
    return hass.config_entries.async_entries(OLD_DOMAIN)


# --- Files --------------------------------------------------------------------


@dataclass
class FileResult:
    removed: list[str] = field(default_factory=list)
    copied: list[str] = field(default_factory=list)
    rewritten: list[str] = field(default_factory=list)


def _is_ours(folder: Path, domain: str) -> bool:
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return manifest.get("domain") == domain and OWNER in manifest.get("codeowners", [])


def move_files(config: Path) -> FileResult:
    """Step 2 (and the old integration's folder from step 1). Runs in the executor."""
    result = FileResult()
    old_integration = config / "custom_components" / OLD_DOMAIN
    if _is_ours(old_integration, OLD_DOMAIN):
        shutil.rmtree(old_integration, ignore_errors=True)
        result.removed.append(f"custom_components/{OLD_DOMAIN}")

    # Stored settings: copied, so the old integration (if it still runs this time) can't
    # write over them. The old files are removed once THEsmartHome runs on its own.
    storage = config / ".storage"
    for old in sorted(storage.glob(f"{OLD}*")) if storage.is_dir() else []:
        new = storage / renamed(old.name)
        if new.exists() or not old.is_file():
            continue
        try:
            data = json.loads(old.read_text(encoding="utf-8"))
        except ValueError:  # also UnicodeDecodeError: a key file or anything not JSON
            shutil.copy2(old, new)
        else:
            if isinstance(data, dict) and isinstance(data.get("key"), str):
                data["key"] = renamed(data["key"])
            new.write_text(json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8")
        result.copied.append(f".storage/{new.name}")

    for rel in OLD_DIRS:
        if (config / rel).is_dir():
            shutil.rmtree(config / rel, ignore_errors=True)
            result.removed.append(rel)
    for sentence in sorted((config / OLD_SENTENCES).rglob(f"{OLD}_*.yaml")) if (config / OLD_SENTENCES).is_dir() else []:
        sentence.unlink()
        result.removed.append(sentence.relative_to(config).as_posix())

    paths = [config / name for name in USER_FILES]
    for pattern in USER_GLOBS:
        paths += sorted(config.glob(pattern))
    for path in paths:
        if not path.is_file() or path.name.endswith(f".{OLD}-backup"):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if OLD not in text and "THEopenHome" not in text:
            continue
        backup = path.with_name(f"{path.name}.{OLD}-backup")
        if not backup.exists():
            shutil.copy2(path, backup)
        tmp = path.with_name(f".{path.name}.{NEW}-tmp")
        tmp.write_text(renamed(text), encoding="utf-8")
        tmp.replace(path)
        result.rewritten.append(path.relative_to(config).as_posix())
    return result


def remove_old_storage(config: Path) -> list[str]:
    """Once THEsmartHome runs on its own: the old stored settings that were copied."""
    storage = config / ".storage"
    removed = []
    for old in sorted(storage.glob(f"{OLD}*")) if storage.is_dir() else []:
        if old.is_file() and (storage / renamed(old.name)).exists():
            old.unlink()
            removed.append(old.name)
    return removed


async def async_load_store(hass: HomeAssistant, store: Any) -> Any:
    """Load a Store; if it has never been saved under its new key, what is under the old one.

    The move copies .storage/theopenhome* to the new names; this also covers panels and TVs
    coming straight from THEhomeDisplay (theopenhome_panels) and a store saved before the move.
    """
    from homeassistant.helpers.storage import Store  # noqa: PLC0415

    data = await store.async_load()
    if data is not None or NEW not in store.key:
        return data
    old_key = store.key.replace(NEW, OLD)
    return await Store(hass, store.version, old_key).async_load()


# --- Registries ---------------------------------------------------------------


@callback
def rename_yaml_entities(hass: HomeAssistant) -> int:
    """Entities the packages define in YAML: new unique IDs and entity IDs, same history."""
    entities = er.async_get(hass)
    count = 0
    for item in list(entities.entities.values()):
        if item.config_entry_id is not None or item.platform in (OLD_DOMAIN, DOMAIN):
            continue
        changes: dict[str, Any] = {}
        if has_old_name(item.unique_id):
            changes["new_unique_id"] = renamed(item.unique_id)
        if has_old_name(item.entity_id):
            new_id = renamed(item.entity_id)
            if entities.async_get(new_id) is None:
                changes["new_entity_id"] = new_id
        if not changes:
            continue
        try:
            entities.async_update_entity(item.entity_id, **changes)
            count += 1
        except ValueError as err:
            _LOGGER.warning("THEsmartHome could not rename %s: %s", item.entity_id, err)
    return count


@callback
def move_labels(hass: HomeAssistant) -> int:
    """Labels with THEopenHome's name get THEsmartHome's, on the same entities, devices and areas."""
    labels = lr.async_get(hass)
    entities, devices, areas = er.async_get(hass), dr.async_get(hass), ar.async_get(hass)
    count = 0
    for label in list(labels.async_list_labels()):
        if not label.label_id.startswith(f"{OLD}_"):
            continue
        new_id = renamed(label.label_id)
        if labels.async_get_label(new_id) is None:
            try:
                created = labels.async_create(
                    renamed(label.name), icon=label.icon, color=label.color, description=label.description
                )
            except ValueError as err:
                _LOGGER.warning("THEsmartHome could not create the label for %s: %s", label.label_id, err)
                continue
            new_id = created.label_id
        for item in list(entities.entities.values()):
            if label.label_id in item.labels:
                entities.async_update_entity(item.entity_id, labels=(item.labels - {label.label_id}) | {new_id})
        for device in list(devices.devices.values()):
            if label.label_id in device.labels:
                devices.async_update_device(device.id, labels=(device.labels - {label.label_id}) | {new_id})
        for area in list(areas.async_list_areas()):
            if label.label_id in area.labels:
                areas.async_update(area.id, labels=(area.labels - {label.label_id}) | {new_id})
        labels.async_delete(label.label_id)
        count += 1
    return count


async def async_update_pipelines(hass: HomeAssistant) -> int:
    """Voice assistants that use THEopenHome's agent or speech-to-text."""
    if "assist_pipeline" not in hass.config.components:
        return 0
    from homeassistant.components import assist_pipeline  # noqa: PLC0415

    count = 0
    for pipeline in assist_pipeline.async_get_pipelines(hass):
        changes = {
            name: renamed(value)
            for name in PIPELINE_FIELDS
            if isinstance(value := getattr(pipeline, name, None), str) and has_old_name(value)
        }
        if changes:
            await assist_pipeline.async_update_pipeline(hass, pipeline, **changes)
            count += 1
    return count


@callback
def move_registries(hass: HomeAssistant, old_id: str, entry: ConfigEntry) -> None:
    """The old entry's entities and devices become the new entry's, with THEsmartHome's IDs."""
    # Entities first: taking the old entry off a device removes its entities still on it.
    entities = er.async_get(hass)
    for item in er.async_entries_for_config_entry(entities, old_id):
        state = hass.states.get(item.entity_id)
        if state is not None and state.attributes.get(ATTR_RESTORED):
            # "Unavailable" written by Home Assistant for an entity nobody provides.
            hass.states.async_remove(item.entity_id)
        extra = {"new_unique_id": renamed(item.unique_id)} if has_old_name(item.unique_id) else {}
        try:
            entities.async_update_entity_platform(
                item.entity_id, DOMAIN, new_config_entry_id=entry.entry_id, **extra
            )
        except ValueError:
            _LOGGER.warning("THEsmartHome could not move %s", item.entity_id)
            continue
        if has_old_name(item.entity_id) and entities.async_get(new_id := renamed(item.entity_id)) is None:
            entities.async_update_entity(item.entity_id, new_entity_id=new_id)
    devices = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(devices, old_id):
        changes: dict[str, Any] = {"add_config_entry_id": entry.entry_id}
        if any(has_old_name(f"{d} {i}") for d, i in device.identifiers):
            changes["new_identifiers"] = {(renamed(d), renamed(i)) for d, i in device.identifiers}
        if has_old_name(device.name):
            changes["name"] = renamed(device.name)
        if has_old_name(device.manufacturer):
            changes["manufacturer"] = renamed(device.manufacturer)
        devices.async_update_device(device.id, **changes)
        devices.async_update_device(device.id, remove_config_entry_id=old_id)


# --- The move -----------------------------------------------------------------


async def async_move(hass: HomeAssistant) -> int:
    """Steps 1 to 5. Returns how many entries were moved."""
    old = old_entries(hass)
    for entry in old:
        if entry.state is ConfigEntryState.LOADED:
            await hass.config_entries.async_unload(entry.entry_id)
    files = await hass.async_add_executor_job(move_files, Path(hass.config.config_dir))
    _LOGGER.info(
        "THEsmartHome: moved from THEopenHome, removed %s, copied %s, rewrote %s (backups *.%s-backup)",
        files.removed,
        files.copied,
        files.rewritten,
        OLD,
    )
    renamed_entities = rename_yaml_entities(hass)
    moved_labels = move_labels(hass)
    pipelines = await async_update_pipelines(hass)
    _LOGGER.info(
        "THEsmartHome: %d YAML entities, %d labels and %d voice assistants renamed",
        renamed_entities,
        moved_labels,
        pipelines,
    )

    # The house first: devices are set up after it.
    moved = 0
    for entry in sorted(old, key=lambda e: e.data.get("kind", "house") != "house"):
        if entry.source == SOURCE_IGNORE:
            await hass.config_entries.async_remove(entry.entry_id)
            continue
        await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_RENAME},
            data={
                "title": renamed(entry.title),
                "unique_id": entry.unique_id,
                "data": {**entry.data, CONF_RENAMED_FROM: entry.entry_id},
                "options": dict(entry.options),
            },
        )
        moved += 1
    ir.async_delete_issue(hass, "homeassistant", f"integration_not_found.{OLD_DOMAIN}")
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_RESTART,
        is_fixable=True,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_RESTART,
    )
    return moved


def flow_args(data: dict[str, Any]) -> dict[str, Any]:
    """async_create_entry's arguments for an entry made by async_move."""
    return {"title": data["title"], "data": data["data"], "options": data.get("options") or {}}


async def async_take_over(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Before a moved entry's devices and entities are set up: take the old entry's."""
    old_id = entry.data.get(CONF_RENAMED_FROM)
    if not old_id:
        return
    move_registries(hass, old_id, entry)
    if (old := hass.config_entries.async_get_entry(old_id)) is not None:
        await hass.config_entries.async_remove(old.entry_id)
    hass.config_entries.async_update_entry(
        entry, data={k: v for k, v in entry.data.items() if k != CONF_RENAMED_FROM}
    )


async def async_clean_up(hass: HomeAssistant) -> None:
    """When the house starts and THEopenHome is gone: the stored settings it left."""
    if old_entries(hass) or OLD_DOMAIN in hass.config.components:
        return
    removed = await hass.async_add_executor_job(remove_old_storage, Path(hass.config.config_dir))
    if removed:
        _LOGGER.info("THEsmartHome: removed THEopenHome's stored settings %s", removed)
