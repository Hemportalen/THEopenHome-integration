"""Installing THEtv from Home Assistant over ADB (with a pretend TV), and adding it from a panel."""

from __future__ import annotations

from ipaddress import ip_address
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from homeassistant.config_entries import SOURCE_ZEROCONF
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from custom_components.thesmarthome.panels import thetv_install, tv_scan
from custom_components.thesmarthome.panels.const import DOMAIN, ENTRY_DOMAIN
from custom_components.thesmarthome.panels.thetv_install import OLD_THETV, THETV, TvInstallError, Tv


class FakeTv:
    """Answers the shell commands the installer sends, like an Android TV with Google TV's launcher."""

    def __init__(self, leanback: bool = True, install_ok: bool = True) -> None:
        self.leanback = leanback
        self.install_ok = install_ok
        self.disabled: set[str] = set()
        self.commands: list[str] = []
        self.pushed: list[str] = []
        self.home = "com.google.android.apps.tv.launcherx/.home.HomeActivity"
        self.settings: dict[str, str] = {"screensaver_components": "com.google.android.backdrop/.Backdrop"}
        self.old_app = False

    async def shell(self, command: str, **_: Any) -> str:
        self.commands.append(command)
        if command == "getprop ro.product.model":
            return "Chromecast"
        if command == "getprop ro.build.version.release":
            return "12"
        if command == "getprop ro.build.version.sdk":
            return "31"
        if command == "pm list features":
            return "feature:android.software.leanback\r\n" if self.leanback else "feature:android.hardware.touchscreen\n"
        if command.startswith("cmd package resolve-activity"):
            return f"priority=0\n{self.home}\n"
        if command.startswith("cmd package query-activities"):
            homes = [] if "com.google.android.apps.tv.launcherx" in self.disabled else [self.home]
            return "\n".join([*homes, "com.android.tv.settings/.MainSettings", f"{THETV}/.MainActivity"])
        if command.startswith("cmd package set-home-activity"):
            self.home = command.split()[-1]
            return ""
        if command.startswith("pm install"):
            return "Success" if self.install_ok else "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE]"
        if command.startswith("pm disable-user"):
            self.disabled.add(command.split()[-1])
            return f"Package {command.split()[-1]} new state: disabled-user"
        if command == f"pm list packages {OLD_THETV}":
            return f"package:{OLD_THETV}\n" if self.old_app else ""
        if command == f"pm uninstall {OLD_THETV}":
            self.old_app = False
            return "Success"
        if command == f"pm uninstall {THETV}":
            self.uninstalled = True
            return "Success"
        if command.startswith("pm enable"):
            self.disabled.discard(command.split()[-1])
            return ""
        if command == "pm list packages -d":
            return "\n".join(f"package:{p}" for p in sorted(self.disabled))
        if command.startswith("settings get secure "):
            return self.settings.get(command.split()[-1], "null")
        if command.startswith("settings put secure "):
            _, _, _, key, value = command.split(" ", 4)
            self.settings[key] = value
            return ""
        return ""

    async def push(self, local: str, remote: str, **_: Any) -> None:
        self.pushed.append(local)

    async def close(self) -> None:
        pass


@pytest.fixture
def apk(tmp_path: Path):  # noqa: ANN201
    path = tmp_path / "THEtv.apk"
    path.write_bytes(b"PK")
    with patch.object(thetv_install, "apk_path", return_value=path):
        yield path


def _connect(tv: FakeTv, approve: bool = True):  # noqa: ANN202
    async def connect(hass: HomeAssistant, host: str, on_approve: Any = None) -> Tv:
        if approve and on_approve:
            on_approve()
        return Tv(tv)

    return patch.object(thetv_install, "connect", connect)


async def test_install_and_restore(hass: HomeAssistant, apk: Path) -> None:
    tv = FakeTv()
    steps: list[str] = []
    with _connect(tv):
        info = await thetv_install.get(hass).install("192.168.1.51", steps.append)
    assert info["model"] == "Chromecast"
    assert steps == ["connecting", "approve", "checking", "backup", "installing", "home", "done"]
    assert tv.pushed == [str(apk)]
    assert tv.home == f"{THETV}/.MainActivity"
    assert "com.google.android.apps.tv.launcherx" in tv.disabled
    assert tv.settings["screensaver_components"] == f"{THETV}/.TvDream"
    assert tv.settings["enabled_accessibility_services"] == f"{THETV}/{THETV}.TvKeys"

    with _connect(tv):
        await thetv_install.get(hass).restore("192.168.1.51")
    assert tv.disabled == set()
    assert tv.home == "com.google.android.apps.tv.launcherx/.home.HomeActivity"
    assert tv.settings["screensaver_components"] == "com.google.android.backdrop/.Backdrop"
    assert "settings delete secure enabled_accessibility_services" in tv.commands
    assert tv.uninstalled


async def test_install_removes_the_app_from_before_the_rename(hass: HomeAssistant, apk: Path) -> None:
    """A TV with Nova (the app's name before it became THEtv): THEtv takes its place."""
    tv = FakeTv()
    tv.old_app = True
    tv.home = f"{OLD_THETV}/.MainActivity"
    tv.settings["screensaver_components"] = f"{OLD_THETV}/.NovaDream"
    tv.settings["enabled_accessibility_services"] = f"com.example/.Reader:{OLD_THETV}/{OLD_THETV}.NovaKeys"
    with _connect(tv):
        await thetv_install.get(hass).install("192.168.1.51", lambda _step: None)
    assert not tv.old_app
    assert tv.home == f"{THETV}/.MainActivity"
    assert tv.settings["enabled_accessibility_services"] == f"com.example/.Reader:{THETV}/{THETV}.TvKeys"
    # Nova was not the TV's own home screen or screensaver: restoring does not bring it back.
    backup = next(iter(thetv_install.get(hass).backups.values()))
    assert backup["home"] == ""


async def test_not_a_tv(hass: HomeAssistant, apk: Path) -> None:
    with _connect(FakeTv(leanback=False)), pytest.raises(TvInstallError) as err:
        await thetv_install.get(hass).install("192.168.1.51", lambda _s: None)
    assert err.value.key == "not_android_tv"


async def test_install_refused(hass: HomeAssistant, apk: Path) -> None:
    with _connect(FakeTv(install_ok=False)), pytest.raises(TvInstallError) as err:
        await thetv_install.get(hass).install("192.168.1.51", lambda _s: None)
    assert err.value.key == "install_failed"
    assert "INCOMPATIBLE" in err.value.detail


async def test_no_apk(hass: HomeAssistant) -> None:
    with patch.object(thetv_install, "apk_path", return_value=None), pytest.raises(TvInstallError) as err:
        await thetv_install.get(hass).install("192.168.1.51", lambda _s: None)
    assert err.value.key == "no_apk"


async def _found_one(hass: HomeAssistant) -> dict:
    info = ZeroconfServiceInfo(
        ip_address=ip_address("192.168.1.51"), ip_addresses=[], port=6466, hostname="android-1.local.",
        type="_androidtvremote2._tcp.local.", name="Vardagsrum._androidtvremote2._tcp.local.",
        properties={"bt": "AA:BB:CC:00:00:01"},
    )
    with patch.object(tv_scan, "PROBE_DELAYS", (0,)), patch.object(tv_scan, "thetv_answers", AsyncMock(return_value=False)):
        await hass.config_entries.flow.async_init(ENTRY_DOMAIN, context={"source": SOURCE_ZEROCONF}, data=info)
        await hass.async_block_till_done()
    return next(f for f in hass.config_entries.flow.async_progress() if f["step_id"] == "plain_tv_found")


async def _run(hass: HomeAssistant, flow_id: str) -> dict:
    result = await hass.config_entries.flow.async_configure(flow_id, {"next_step_id": "plain_tv_install"})
    while result["type"] is FlowResultType.SHOW_PROGRESS:
        await hass.async_block_till_done(wait_background_tasks=True)
        result = await hass.config_entries.flow.async_configure(flow_id)
    return result


async def test_install_from_the_card(hass: HomeAssistant, apk: Path, aioclient_mock) -> None:  # noqa: ANN001
    aioclient_mock.post("http://192.168.1.51:4940/api/ha/pair/start", json={"id": "tv1", "name": "Vardagsrum"})
    card = await _found_one(hass)
    flows = hass.config_entries.flow
    result = await flows.async_configure(card["flow_id"], {})
    assert result["type"] is FlowResultType.MENU
    with _connect(FakeTv()):
        result = await _run(hass, card["flow_id"])
    # THEtv started and shows its code: on the same card, the code and the room.
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "plain_tv_pair"
    assert result["description_placeholders"] == {"name": "Vardagsrum"}
    assert tv_scan.get(hass).visible()[0]["install"]["step"] == "pair"

    async def finish(method, url, data, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

        return AiohttpClientMockResponse(method, url, json={"ok": data["code"] == "482913"})

    aioclient_mock.post("http://192.168.1.51:4940/api/ha/pair/finish", side_effect=finish)
    area = ar.async_get(hass).async_create("Vardagsrum")
    with patch("custom_components.thesmarthome.panels.tv_flow.get_url", return_value="http://192.168.1.2:8123"):
        result = await flows.async_configure(card["flow_id"], {"code": "000000", "room": area.id})
        assert result["errors"] == {"base": "wrong_code"}
        result = await flows.async_configure(card["flow_id"], {"code": "482913", "room": area.id})
    await hass.async_block_till_done()
    # Added, in its room; then its power button (no IR transmitter here: skip).
    entry = next(e for e in hass.config_entries.async_entries(ENTRY_DOMAIN) if e.unique_id == "tv-tv1")
    assert entry.data["room"] == area.id
    assert result["step_id"] == "tv_power"
    result = await flows.async_configure(card["flow_id"], {"emitter": "none"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "plain_tv_added"
    assert tv_scan.get(hass).visible() == []
    # THEtv announces itself on the network: no second card for it.
    thetv = ZeroconfServiceInfo(
        ip_address=ip_address("192.168.1.51"), ip_addresses=[], port=4940, hostname="thetv-app.local.",
        type="_thetv._tcp.local.", name="Vardagsrum._thetv._tcp.local.", properties={"id": "tv1", "name": "Vardagsrum"},
    )
    result = await flows.async_init(ENTRY_DOMAIN, context={"source": SOURCE_ZEROCONF}, data=thetv)
    assert result["reason"] == "already_configured"


async def test_install_failed_on_the_card(hass: HomeAssistant, apk: Path) -> None:
    card = await _found_one(hass)
    flows = hass.config_entries.flow
    await flows.async_configure(card["flow_id"], {})
    with _connect(FakeTv(leanback=False)):
        result = await _run(hass, card["flow_id"])
    assert result["step_id"] == "plain_tv_result"
    assert result["errors"] == {"base": "not_android_tv"}


async def test_install_and_add_from_a_panel(hass: HomeAssistant, apk: Path, aioclient_mock) -> None:  # noqa: ANN001
    """The panel's path: install, the TV shows its code, the code and the room add the TV."""
    await _found_one(hass)
    scan = tv_scan.get(hass)
    key = scan.visible()[0]["key"]
    aioclient_mock.post("http://192.168.1.51:4940/api/ha/pair/start", json={"id": "tv1", "name": "Vardagsrum"})
    aioclient_mock.post("http://192.168.1.51:4940/api/ha/pair/finish", json={"ok": True})
    with _connect(FakeTv()):
        await scan.install_task(key)
    # Straight from the install, THEtv shows its code.
    assert scan.installs[key]["step"] == "pair"
    with patch(
        "custom_components.thesmarthome.panels.tv_flow.get_url", return_value="http://192.168.1.2:8123"
    ):
        await scan.pair(key, "123456", None)
    await hass.async_block_till_done()
    entries = hass.config_entries.async_entries(ENTRY_DOMAIN)
    assert [e.unique_id for e in entries] == ["tv-tv1"]
    assert entries[0].data["host"] == "192.168.1.51"
    assert scan.visible() == []
