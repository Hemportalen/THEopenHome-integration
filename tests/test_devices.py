"""Tests for THEsmartHome devices: one entry per device, one card per type, moved settings."""

from ipaddress import ip_address
from pathlib import Path
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_ZEROCONF
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.const import CONF_MODULES, DOMAIN

ESPHOME_ADD = "custom_components.thesmarthome.config_flow.async_add_to_esphome"


def _zeroconf(mac: str, host: str, project: str = "THEsmartHome.THEwallSwitch") -> ZeroconfServiceInfo:
    return ZeroconfServiceInfo(
        ip_address=ip_address(host),
        ip_addresses=[ip_address(host)],
        hostname=f"wallswitch-{mac[-2:]}.local.",
        name=f"wallswitch-{mac[-2:]}._esphomelib._tcp.local.",
        port=6053,
        type="_esphomelib._tcp.local.",
        properties={"project_name": project, "mac": mac, "friendly_name": f"THEwallSwitch {mac[-2:]}"},
    )


async def _house(hass: HomeAssistant, options: dict | None = None) -> MockConfigEntry:
    (Path(hass.config.config_dir) / "configuration.yaml").write_text("homeassistant:\n  name: Home\n")
    entry = MockConfigEntry(domain=DOMAIN, options={CONF_MODULES: [], **(options or {})})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _devices(hass: HomeAssistant) -> list:
    return [e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("kind") == "wallswitch"]


async def test_many_found_share_one_card(hass: HomeAssistant) -> None:
    await _house(hass)
    flows = hass.config_entries.flow
    first = await flows.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_zeroconf("aabbccddee01", "192.168.1.21"))
    assert first["type"] is FlowResultType.FORM
    assert first["step_id"] == "found"

    for n in (2, 3):
        other = await flows.async_init(
            DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_zeroconf(f"aabbccddee0{n}", f"192.168.1.2{n}")
        )
        assert other["type"] is FlowResultType.ABORT
        assert other["reason"] == "already_in_progress"

    cards = [f for f in flows.async_progress_by_handler(DOMAIN)]
    assert len(cards) == 1
    assert cards[0]["context"]["title_placeholders"] == {"name": "THEwallSwitch (3)"}

    kitchen = ar.async_get(hass).async_create("Kök")
    hall = ar.async_get(hass).async_create("Hall")
    with patch(ESPHOME_ADD, return_value=True):
        # Opening the card lists all three; add two now.
        result = await flows.async_configure(first["flow_id"], {})
        assert result["step_id"] == "pick"
        assert result["description_placeholders"]["count"] == "3"
        result = await flows.async_configure(first["flow_id"], {"devices": ["aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"]})
        assert result["step_id"] == "device"
        assert result["description_placeholders"]["number"] == "1"
        result = await flows.async_configure(result["flow_id"], {"name": "Kök vid dörren", "area": kitchen.id})
        assert result["step_id"] == "device"
        result = await flows.async_configure(result["flow_id"], {"name": "Hall", "area": hall.id})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

    added = {e.unique_id: e for e in _devices(hass)}
    assert set(added) == {"aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"}
    assert added["aa:bb:cc:dd:ee:01"].title == "Kök vid dörren"
    assert added["aa:bb:cc:dd:ee:01"].data["area"] == kitchen.id
    assert added["aa:bb:cc:dd:ee:02"].data["host"] == "192.168.1.22"


async def test_name_and_room_go_to_the_device(hass: HomeAssistant) -> None:
    await _house(hass)
    kitchen = ar.async_get(hass).async_create("Kök")
    with patch(ESPHOME_ADD, return_value=True):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_zeroconf("aabbccddee01", "192.168.1.21")
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"devices": ["aa:bb:cc:dd:ee:01"]})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": "Kök", "area": kitchen.id})
        await hass.async_block_till_done()
    entry = _devices(hass)[0]

    # ESPHome adds the device afterwards: it gets the name and room then, once.
    esphome = MockConfigEntry(domain="esphome")
    esphome.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_or_create(
        config_entry_id=esphome.entry_id,
        identifiers={("esphome", "x")},
        connections={(dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:01")},
        manufacturer="THEsmartHome",
        model="THEwallSwitch",
        name="wallswitch-01",
    )
    await hass.async_block_till_done()
    device = dev_reg.async_get(device.id)
    assert device.name_by_user == "Kök"
    assert device.area_id == kitchen.id
    assert entry.entry_id in device.config_entries
    assert entry.data["apply"] is False

    # A later change on the device page is kept after a restart.
    dev_reg.async_update_device(device.id, area_id=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert dev_reg.async_get(device.id).area_id is None


async def test_known_device_is_not_found_again(hass: HomeAssistant) -> None:
    await _house(hass)
    MockConfigEntry(domain=DOMAIN, unique_id="aa:bb:cc:dd:ee:01", data={"kind": "wallswitch", "mac": "aa:bb:cc:dd:ee:01", "host": "192.168.1.21"}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_zeroconf("aabbccddee01", "192.168.1.50")
    )
    assert result["reason"] == "already_configured"
    assert _devices(hass)[0].data["host"] == "192.168.1.50"


async def test_other_esphome_devices_are_ignored(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_zeroconf("aabbccddee09", "192.168.1.29", "acme.thing")
    )
    assert result["reason"] == "not_supported"


async def test_old_firmware_name_is_found(hass: HomeAssistant) -> None:
    await _house(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_zeroconf("aabbccddee01", "192.168.1.21", "THEsmartHome.Wall Switch")
    )
    assert result["step_id"] == "found"


async def test_add_by_hand_lists_esphome_devices(hass: HomeAssistant) -> None:
    await _house(hass)
    esphome = MockConfigEntry(domain="esphome")
    esphome.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=esphome.entry_id,
        identifiers={("esphome", "x")},
        connections={(dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:07")},
        manufacturer="THEsmartHome",
        model="THEwallSwitch",
        name="wallswitch-07",
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    # THEwallSwitch, or a weather station.
    assert result["step_id"] == "add"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"kind": "wallswitch"})
    assert result["step_id"] == "pick"
    with patch(ESPHOME_ADD, return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"devices": ["aa:bb:cc:dd:ee:07"]})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": "Sovrum"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Sovrum"


async def test_add_by_hand_with_nothing_found(hass: HomeAssistant) -> None:
    """Nothing found on the network: a weather station can still be added."""
    await _house(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["step_id"] == "add"
    options = result["data_schema"].schema["kind"].config["options"]
    # A weather station, and a wall panel or THEtv by its address.
    assert [o["value"] for o in options] == ["weather_station", "panel", "tv"]


async def test_settings_move_from_the_house_entry(hass: HomeAssistant) -> None:
    esphome = MockConfigEntry(domain="esphome")
    esphome.add_to_hass(hass)
    controller = dr.async_get(hass).async_get_or_create(
        config_entry_id=esphome.entry_id,
        identifiers={("esphome", "ctrl")},
        connections={(dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:01")},
        manufacturer="THEsmartHome",
        model="Wall Switch",
        name="Wall Switch a1b2c3",
    )
    slots = {"1": {"type": "knob", "name": "Soffa", "category": "volume", "entity": "media_player.tv"}}
    house = await _house(hass, {"wallswitch": {controller.id: slots}})
    await hass.async_block_till_done()

    assert "wallswitch" not in house.options
    moved = _devices(hass)
    assert len(moved) == 1
    assert moved[0].unique_id == "aa:bb:cc:dd:ee:01"
    assert moved[0].options["slots"] == slots
    assert moved[0].title == "Wall Switch a1b2c3"
    assert moved[0].entry_id in dr.async_get(hass).async_get(controller.id).config_entries


async def test_reconfigure_device(hass: HomeAssistant) -> None:
    await _house(hass)
    esphome = MockConfigEntry(domain="esphome")
    esphome.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=esphome.entry_id,
        identifiers={("esphome", "x")},
        connections={(dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:01")},
        manufacturer="THEsmartHome",
        model="THEwallSwitch",
        name="wallswitch-01",
    )
    entry = MockConfigEntry(domain=DOMAIN, unique_id="aa:bb:cc:dd:ee:01", title="Hall", data={"kind": "wallswitch", "mac": "aa:bb:cc:dd:ee:01"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    office = ar.async_get(hass).async_create("Kontor")

    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure_device"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": "Kontor", "area": office.id})
    assert result["reason"] == "reconfigure_successful"
    assert entry.title == "Kontor"
    device = dr.async_get(hass).async_get(device.id)
    assert device.name_by_user == "Kontor"
    assert device.area_id == office.id


async def test_reconfigure_house_changes_modules(hass: HomeAssistant) -> None:
    house = await _house(hass)
    result = await house.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_MODULES: ["climate"]})
    assert result["reason"] == "reconfigure_successful"
    assert house.options[CONF_MODULES] == ["climate"]


async def test_satellite1_is_found(hass: HomeAssistant) -> None:
    await _house(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=_zeroconf("aabbccddee11", "192.168.1.41", "FutureProofHomes.Satellite1"),
    )
    assert result["step_id"] == "found"
    assert result["description_placeholders"]["type"] == "Satellite1"
    # A THEwallSwitch found at the same time gets a card of its own.
    other = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_zeroconf("aabbccddee01", "192.168.1.21")
    )
    assert other["step_id"] == "found"
    assert other["description_placeholders"]["type"] == "THEwallSwitch"


async def test_satellite1_settings(hass: HomeAssistant) -> None:
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import async_mock_service

    await _house(hass)
    esphome = MockConfigEntry(domain="esphome")
    esphome.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=esphome.entry_id,
        identifiers={("esphome", "sat")},
        connections={(dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:11")},
        manufacturer="FutureProofHomes",
        model="Satellite1",
        name="satellite1-a1b2c3",
    )
    ent_reg = er.async_get(hass)

    def add(domain, key, state, translation_key=None, name=None, options=None):
        entry = ent_reg.async_get_or_create(
            domain, "esphome", key, device_id=device.id, config_entry=esphome,
            translation_key=translation_key, original_name=name,
        )
        hass.states.async_set(entry.entity_id, state, {"options": options} if options else {})
        return entry.entity_id

    wake = add("select", "ww", "Okay Nabu", translation_key="wake_word", options=["Okay Nabu", "Hey Jarvis"])
    pipe = add("select", "pipe", "preferred", translation_key="pipeline", options=["preferred", "Huset"])
    add("select", "sens", "Slightly sensitive", name="Wake word sensitivity", options=["Slightly sensitive", "Very sensitive"])
    sound = add("switch", "snd", "on", name="Wake sound")

    entry = MockConfigEntry(domain=DOMAIN, unique_id="aa:bb:cc:dd:ee:11", title="Kök", data={"kind": "satellite1", "mac": "aa:bb:cc:dd:ee:11"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)

    selects = async_mock_service(hass, "select", "select_option")
    switch_off = async_mock_service(hass, "switch", "turn_off")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert set(result["menu_options"]) == {"role", "reply", "satellite1"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "satellite1"})
    assert result["step_id"] == "satellite1"
    assert set(result["data_schema"].schema) == {"wake_word", "sensitivity", "pipeline", "wake_sound"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"wake_word": "Hey Jarvis", "sensitivity": "Slightly sensitive", "pipeline": "Huset", "wake_sound": False},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # Only what changed is set.
    assert {(c.data["entity_id"], c.data["option"]) for c in selects} == {(wake, "Hey Jarvis"), (pipe, "Huset")}
    assert [c.data["entity_id"] for c in switch_off] == [sound]


async def test_satellite1_offline(hass: HomeAssistant) -> None:
    await _house(hass)
    entry = MockConfigEntry(domain=DOMAIN, unique_id="aa:bb:cc:dd:ee:11", title="Kök", data={"kind": "satellite1", "mac": "aa:bb:cc:dd:ee:11"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "satellite1"})
    assert result["reason"] == "satellite1_offline"
