"""THEopenHome moves to THEsmartHome (see rename.py)."""

from __future__ import annotations

import json
from pathlib import Path

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import label_registry as lr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.const import CONF_COMPANIONS, CONF_MODULES, DOMAIN
from custom_components.thesmarthome.rename import move_files, renamed

OLD = "theopenhome"


def _old_setup(hass: HomeAssistant) -> dict:
    """What THEopenHome 0.13 left: its folder, files, entries, devices, entities and labels."""
    config = Path(hass.config.config_dir)
    folder = config / "custom_components" / OLD
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps({"domain": OLD, "codeowners": ["@Hemportalen"]}))
    (config / "configuration.yaml").write_text("homeassistant:\n  packages: !include_dir_named packages\n")
    (config / "packages/theopenhome/core").mkdir(parents=True)
    (config / "packages/theopenhome/core/theopenhome_core.yaml").write_text("input_boolean:\n  theopenhome_x:\n")
    (config / "automations.yaml").write_text(
        "- id: '1'\n  alias: Kväll\n  triggers:\n  - trigger: state\n    entity_id: input_select.theopenhome_house_mode\n"
    )
    (config / "esphome").mkdir()
    (config / "esphome/satellite1-kok.yaml").write_text("packages:\n  theopenhome_timers: !include theopenhome/timers.yaml\n")
    (config / ".storage").mkdir()
    (config / ".storage/theopenhome_panels").write_text(
        json.dumps({"version": 1, "key": "theopenhome_panels", "data": {"house": {"name": "Villa"}}})
    )
    (config / ".storage/theopenhome_panels_adbkey").write_bytes(b"\x00\xffkey")

    house = MockConfigEntry(
        domain=OLD, title="THEopenHome", unique_id="house", data={"kind": "house"},
        options={CONF_MODULES: ["presence"], CONF_COMPANIONS: False},
    )
    house.add_to_hass(hass)
    switch = MockConfigEntry(
        domain=OLD, title="Hall", unique_id="aa:bb:cc:dd:ee:ff", data={"kind": "wallswitch", "mac": "aa:bb:cc:dd:ee:ff"}
    )
    switch.add_to_hass(hass)

    devices, entities, labels = dr.async_get(hass), er.async_get(hass), lr.async_get(hass)
    house_device = devices.async_get_or_create(
        config_entry_id=house.entry_id, identifiers={(OLD, "house")}, name="THEopenHome", manufacturer="THEopenHome"
    )
    devices.async_update_device(house_device.id, area_id="hall")
    wake = entities.async_get_or_create(
        "sensor", OLD, "theopenhome_wake_word", config_entry=house, device_id=house_device.id,
        suggested_object_id="theopenhome_wake_word",
    )
    custom = entities.async_get_or_create("button", OLD, "theopenhome_suggestion_yes", config_entry=house)
    entities.async_update_entity(custom.entity_id, new_entity_id="button.mitt_ja")
    # Defined in YAML by the packages, with a label on it.
    evening = labels.async_create("THEopenHome evening", icon="mdi:weather-sunset")
    mode = entities.async_get_or_create(
        "input_select", "input_select", "theopenhome_house_mode", suggested_object_id="theopenhome_house_mode"
    )
    entities.async_update_entity(mode.entity_id, labels={evening.label_id})
    return {"house": house, "switch": switch, "device": house_device, "wake": wake, "mode": mode}


async def test_move_from_theopenhome(hass: HomeAssistant) -> None:
    old = _old_setup(hass)
    config = Path(hass.config.config_dir)

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "move"
    assert result["description_placeholders"] == {"count": "2"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "renamed"
    await hass.async_block_till_done()

    # One THEsmartHome entry per THEopenHome entry, with the same data and options.
    assert hass.config_entries.async_entries(OLD) == []
    new = {e.unique_id: e for e in hass.config_entries.async_entries(DOMAIN)}
    assert set(new) == {"house", "aa:bb:cc:dd:ee:ff"}
    house = new["house"]
    assert house.title == "THEsmartHome"
    assert house.data == {"kind": "house"}
    assert house.options == old["house"].options
    assert new["aa:bb:cc:dd:ee:ff"].data == old["switch"].data

    # Devices and entities follow, with THEsmartHome's IDs; an ID the user chose stays.
    devices, entities = dr.async_get(hass), er.async_get(hass)
    device = devices.async_get(old["device"].id)
    assert device.identifiers == {(DOMAIN, "house")}
    assert device.config_entries == {house.entry_id}
    assert (device.area_id, device.name, device.manufacturer) == ("hall", "THEsmartHome", "THEsmartHome")
    wake = entities.async_get("sensor.thesmarthome_wake_word")
    assert wake is not None and wake.id == old["wake"].id
    assert (wake.platform, wake.unique_id, wake.config_entry_id) == (DOMAIN, "thesmarthome_wake_word", house.entry_id)
    assert entities.async_get("button.mitt_ja").unique_id == "thesmarthome_suggestion_yes"
    assert not [e for e in entities.entities.values() if e.platform == OLD]

    # The packages' YAML entities and labels: new IDs, same registry entries (same history).
    mode = entities.async_get("input_select.thesmarthome_house_mode")
    assert mode is not None and mode.id == old["mode"].id
    assert mode.unique_id == "thesmarthome_house_mode"
    assert mode.labels == {"thesmarthome_evening"}
    labels = lr.async_get(hass)
    assert labels.async_get_label("theopenhome_evening") is None
    assert labels.async_get_label("thesmarthome_evening").icon == "mdi:weather-sunset"

    # Files: the old integration and packages are gone, the user's files name the new IDs.
    assert not (config / "custom_components" / OLD).exists()
    assert not (config / "packages/theopenhome").exists()
    assert (config / "packages/thesmarthome/core").is_dir()
    assert "input_select.thesmarthome_house_mode" in (config / "automations.yaml").read_text()
    assert "theopenhome" in (config / "automations.yaml.theopenhome-backup").read_text()
    assert "!include thesmarthome/timers.yaml" in (config / "esphome/satellite1-kok.yaml").read_text()
    stored = json.loads((config / ".storage/thesmarthome_panels").read_text())
    assert stored["key"] == "thesmarthome_panels" and stored["data"]["house"]["name"] == "Villa"
    assert (config / ".storage/thesmarthome_panels_adbkey").read_bytes() == b"\x00\xffkey"

    issue = ir.async_get(hass).async_get_issue(DOMAIN, "renamed_restart")
    assert issue is not None and issue.is_fixable

    # Adding THEsmartHome again now adds devices, it does not move anything.
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result.get("step_id") != "move"


async def test_after_the_restart_the_old_storage_goes(hass: HomeAssistant) -> None:
    _old_setup(hass)
    config = Path(hass.config.config_dir)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    house = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.unique_id == "house")
    assert await hass.config_entries.async_reload(house.entry_id)
    await hass.async_block_till_done()
    assert not (config / ".storage/theopenhome_panels").exists()
    assert (config / ".storage/thesmarthome_panels").exists()


def test_files_of_someone_else_are_left_alone(tmp_path: Path) -> None:
    folder = tmp_path / "custom_components" / OLD
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps({"domain": OLD, "codeowners": ["@someone"]}))
    (tmp_path / "scripts.yaml").write_text("hej:\n  sequence: []\n")
    result = move_files(tmp_path)
    assert folder.exists()
    assert result.rewritten == []
    assert not (tmp_path / "scripts.yaml.theopenhome-backup").exists()


def test_renamed() -> None:
    assert renamed("THEopenHome theopenhome_x THEOPENHOME_DB") == "THEsmartHome thesmarthome_x THESMARTHOME_DB"
