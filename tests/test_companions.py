"""Tests for the companions: the bundled panels integration, Met.no and the apps."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import zipfile

from homeassistant.components.hassio import AddonError, AddonInfo, AddonState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.theopenhome import companions
from custom_components.theopenhome.companions import async_run as real_run
from custom_components.theopenhome.const import (
    COMPANIONS_DONE,
    CONF_COMPANIONS,
    CONF_KIND,
    CONF_MODULES,
    DOMAIN,
    ISSUE_COMPANIONS,
    KIND_HOUSE,
    PAYLOAD_DIR,
)
from custom_components.theopenhome.installer import SyncResult, install_integrations

# --- the bundled integration ------------------------------------------------------


def _payload(tmp_path: Path, version: str) -> Path:
    payload = tmp_path / "payload"
    (payload / "integrations").mkdir(parents=True)
    with zipfile.ZipFile(payload / "integrations/demo_panels.zip", "w") as zf:
        zf.writestr("manifest.json", json.dumps({"domain": "demo_panels", "version": version}))
        zf.writestr("__init__.py", "")
        zf.writestr("frontend/index.html", "<html></html>")
    return payload


def _installed(config: Path, version: str) -> Path:
    dst = config / "custom_components/demo_panels"
    dst.mkdir(parents=True)
    (dst / "manifest.json").write_text(json.dumps({"version": version}))
    (dst / "mine.txt").write_text("x")
    return dst


def test_bundled_integration_added_when_missing(tmp_path: Path) -> None:
    payload, config = _payload(tmp_path, "0.2.0"), tmp_path / "config"
    result = SyncResult()
    install_integrations(config, payload, ["demo_panels"], result)
    assert (config / "custom_components/demo_panels/frontend/index.html").exists()
    assert result.added == ["custom_components/demo_panels"] and result.changed

    again = SyncResult()
    install_integrations(config, payload, ["demo_panels"], again)
    assert not again.changed


def test_bundled_integration_replaces_older(tmp_path: Path) -> None:
    payload, config = _payload(tmp_path, "0.10.0"), tmp_path / "config"
    dst = _installed(config, "0.9.3")
    result = SyncResult()
    install_integrations(config, payload, ["demo_panels"], result)
    assert result.updated == ["custom_components/demo_panels"]
    assert not (dst / "mine.txt").exists()
    assert json.loads((dst / "manifest.json").read_text())["version"] == "0.10.0"
    assert [p.name for p in dst.parent.iterdir()] == ["demo_panels"]  # nothing staged left behind


def test_newer_integration_left_alone(tmp_path: Path) -> None:
    payload, config = _payload(tmp_path, "0.2.0"), tmp_path / "config"
    dst = _installed(config, "0.3.0")
    result = SyncResult()
    install_integrations(config, payload, ["demo_panels", "not_bundled"], result)
    assert not result.changed and (dst / "mine.txt").exists()


def test_payload_carries_the_panels() -> None:
    with zipfile.ZipFile(PAYLOAD_DIR / "integrations/theopenhome_panels.zip") as zf:
        manifest = json.loads(zf.read("manifest.json"))
        names = zf.namelist()
    assert manifest["domain"] == "theopenhome_panels"
    assert "frontend/index.html" in names
    # Nova.apk, so THEtv can be installed from Home Assistant.
    assert "nova/Nova.apk" in names
    assert not any("__pycache__" in n for n in names)


async def test_house_installs_panels_only_with_the_option(hass: HomeAssistant, no_companions) -> None:
    config = Path(hass.config.config_dir)
    (config / "configuration.yaml").write_text("homeassistant:\n  name: Home\n")
    entry = MockConfigEntry(domain=DOMAIN, options={CONF_MODULES: ["panels"], CONF_COMPANIONS: False})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not (config / "custom_components/theopenhome_panels").exists()
    no_companions.assert_not_called()

    hass.config_entries.async_update_entry(entry, options={CONF_MODULES: ["panels"], CONF_COMPANIONS: True})
    await hass.async_block_till_done()
    assert (config / "custom_components/theopenhome_panels/manifest.json").exists()
    no_companions.assert_called_once()
    assert ir.async_get(hass).async_get_issue(DOMAIN, "restart_required") is not None


# --- Met.no and the apps ------------------------------------------------------------


def _house(hass: HomeAssistant, done: list[str] | None = None) -> MockConfigEntry:
    data = {CONF_KIND: KIND_HOUSE}
    if done is not None:
        data[COMPANIONS_DONE] = done
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)
    return entry


def _met_created(hass: HomeAssistant):
    real = hass.config_entries.flow.async_init

    async def init(handler, *, context=None, data=None):
        if handler == "met":
            assert context == {"source": "onboarding"}
            return {"type": FlowResultType.CREATE_ENTRY}
        return await real(handler, context=context, data=data)

    return patch.object(hass.config_entries.flow, "async_init", side_effect=init)


async def test_without_supervisor_met_added_and_repair(hass: HomeAssistant) -> None:
    entry = _house(hass)
    with _met_created(hass) as init, patch.object(companions, "is_hassio", return_value=False), patch.object(
        companions.persistent_notification, "async_create"
    ) as notify:
        out = await real_run(hass, entry)

    assert init.call_count == 1
    assert out.done == ["met"] and out.failed == []
    assert entry.data[COMPANIONS_DONE] == ["met"]
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_COMPANIONS)
    assert issue is not None and "Music Assistant" in issue.translation_placeholders["apps"]
    assert "Met.no" in notify.call_args.args[1]


async def test_handled_once_only(hass: HomeAssistant) -> None:
    entry = _house(hass, done=["met", "esphome", "music_assistant"])
    with patch.object(hass.config_entries.flow, "async_init") as init, patch.object(
        companions, "is_hassio", return_value=True
    ), patch("homeassistant.components.hassio.AddonManager") as manager, patch.object(
        companions.persistent_notification, "async_create"
    ) as notify:
        out = await real_run(hass, entry)
    init.assert_not_called()
    manager.assert_not_called()
    notify.assert_not_called()
    assert out.added == []


async def test_existing_met_is_kept(hass: HomeAssistant) -> None:
    MockConfigEntry(domain="met", data={}).add_to_hass(hass)
    entry = _house(hass)
    with patch.object(hass.config_entries.flow, "async_init") as init, patch.object(
        companions, "is_hassio", return_value=False
    ):
        out = await real_run(hass, entry)
    init.assert_not_called()
    assert out.done == ["met"] and out.added == []


def _info(state: AddonState) -> AddonInfo:
    return AddonInfo(available=True, hostname=None, options={}, state=state, update_available=False, version=None)


async def test_supervisor_installs_and_starts_the_apps(hass: HomeAssistant) -> None:
    MockConfigEntry(domain="met", data={}).add_to_hass(hass)
    entry = _house(hass)
    managers: dict[str, MagicMock] = {}

    def make(_hass, _logger, name, slug):
        m = MagicMock()
        m.async_install_addon = AsyncMock()
        m.async_start_addon = AsyncMock()
        if slug == "5c53de3b_esphome":
            m.async_get_addon_info = AsyncMock(return_value=_info(AddonState.NOT_INSTALLED))
        else:  # Music Assistant: its store repository is missing at first, then it is installed but stopped
            m.async_get_addon_info = AsyncMock(side_effect=[AddonError("not found"), _info(AddonState.NOT_RUNNING)])
        managers[slug] = m
        return m

    client = MagicMock()
    client.store.add_repository = AsyncMock()
    flow = {"flow_id": "f1", "handler": "music_assistant", "step_id": "hassio_confirm", "context": {"source": "hassio"}}
    with patch.object(companions, "is_hassio", return_value=True), patch(
        "homeassistant.components.hassio.AddonManager", side_effect=make
    ), patch("homeassistant.components.hassio.get_supervisor_client", return_value=client), patch.object(
        hass.config_entries.flow, "async_progress_by_handler", return_value=[flow]
    ), patch.object(hass.config_entries.flow, "async_configure", new=AsyncMock()) as configure, patch.object(
        companions.persistent_notification, "async_create"
    ) as notify:
        out = await real_run(hass, entry)

    esphome, music = managers["5c53de3b_esphome"], managers["d5369777_music_assistant"]
    esphome.async_install_addon.assert_awaited_once()
    esphome.async_start_addon.assert_awaited_once()
    client.store.add_repository.assert_awaited_once()
    assert client.store.add_repository.call_args.args[0].repository.endswith("music-assistant/home-assistant-addon")
    music.async_install_addon.assert_not_awaited()
    music.async_start_addon.assert_awaited_once()
    configure.assert_awaited_once_with("f1", {})
    assert out.added == ["ESPHome Device Builder"]
    assert sorted(entry.data[COMPANIONS_DONE]) == ["esphome", "met", "music_assistant"]
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_COMPANIONS) is None
    assert "ESPHome Device Builder" in notify.call_args.args[1]


async def test_failed_app_is_tried_again(hass: HomeAssistant) -> None:
    MockConfigEntry(domain="met", data={}).add_to_hass(hass)
    MockConfigEntry(domain="music_assistant", data={}).add_to_hass(hass)
    entry = _house(hass)

    def make(_hass, _logger, name, slug):
        m = MagicMock()
        m.async_get_addon_info = AsyncMock(return_value=_info(AddonState.RUNNING))
        if slug == "5c53de3b_esphome":
            m.async_get_addon_info = AsyncMock(side_effect=AddonError("down"))
        return m

    client = MagicMock()
    client.store.add_repository = AsyncMock()
    with patch.object(companions, "is_hassio", return_value=True), patch(
        "homeassistant.components.hassio.AddonManager", side_effect=make
    ), patch("homeassistant.components.hassio.get_supervisor_client", return_value=client), patch.object(
        companions.persistent_notification, "async_create"
    ) as notify:
        out = await real_run(hass, entry)
    assert out.failed == ["ESPHome Device Builder"]
    assert "esphome" not in entry.data[COMPANIONS_DONE]
    assert "music_assistant" in entry.data[COMPANIONS_DONE]
    assert "ESPHome Device Builder" in notify.call_args.args[1]
