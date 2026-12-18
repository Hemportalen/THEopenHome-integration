"""Tests for setup, labels, repairs and the config flow."""

from pathlib import Path
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import label_registry as lr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.const import CONF_COMPANIONS, CONF_MODULES, DOMAIN, LABELS


async def test_flow_creates_entry(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    with patch("custom_components.thesmarthome.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_MODULES: ["lighting", "presence"]}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"] == {CONF_MODULES: ["presence", "lighting"], CONF_COMPANIONS: True}

    # The house is there: adding again adds a device (here only a weather station).
    again = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert again["step_id"] == "add"


async def test_setup_installs_files_labels_and_issues(hass: HomeAssistant) -> None:
    config_dir = Path(hass.config.config_dir)
    (config_dir / "configuration.yaml").write_text("homeassistant:\n  name: Home\n")
    entry = MockConfigEntry(domain=DOMAIN, options={CONF_MODULES: ["presence", "lighting"]})
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert (config_dir / "packages/thesmarthome/lighting/thesmarthome_lighting.yaml").exists()
    assert not (config_dir / "packages/thesmarthome/energy").exists()

    labels = lr.async_get(hass)
    assert labels.async_get_label("thesmarthome_evening") is not None
    assert labels.async_get_label("thesmarthome_notify") is not None  # core
    assert labels.async_get_label("thesmarthome_pool") is None  # outdoor not chosen

    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, "restart_required") is not None


async def test_all_label_names_slug_to_their_ids(hass: HomeAssistant) -> None:
    registry = lr.async_get(hass)
    for label_id, spec in LABELS.items():
        assert registry.async_create(str(spec["name"])).label_id == label_id


async def test_options_flow_removes_module(hass: HomeAssistant) -> None:
    config_dir = Path(hass.config.config_dir)
    (config_dir / "configuration.yaml").write_text("homeassistant:\n  name: Home\n")
    entry = MockConfigEntry(domain=DOMAIN, options={CONF_MODULES: ["energy"]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (config_dir / "packages/thesmarthome/energy").is_dir()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "modules"})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_MODULES: ["climate"]}
    )
    await hass.async_block_till_done()
    assert not (config_dir / "packages/thesmarthome/energy").exists()
    assert (config_dir / "packages/thesmarthome/climate").is_dir()
