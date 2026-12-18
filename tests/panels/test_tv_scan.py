"""TVs on the network without THEtv: found, the card with the install steps, later and never."""

from __future__ import annotations

from ipaddress import ip_address
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import SOURCE_ZEROCONF
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from custom_components.thesmarthome.panels import tv_scan
from custom_components.thesmarthome.panels.const import DOMAIN, ENTRY_DOMAIN


def android_tv(n: int, name: str | None = None) -> ZeroconfServiceInfo:
    name = name or f"TV {n}"
    return ZeroconfServiceInfo(
        ip_address=ip_address(f"192.168.1.5{n}"), ip_addresses=[], port=6466, hostname=f"android-{n}.local.",
        type="_androidtvremote2._tcp.local.", name=f"{name}._androidtvremote2._tcp.local.",
        properties={"bt": f"AA:BB:CC:00:00:0{n}", "md": "Chromecast"},
    )


def thetv_tv(n: int) -> ZeroconfServiceInfo:
    return ZeroconfServiceInfo(
        ip_address=ip_address(f"192.168.1.5{n}"), ip_addresses=[], port=4940, hostname=f"thetv{n}.local.",
        type="_thetv._tcp.local.", name=f"THEtv {n}._thetv._tcp.local.", properties={"id": f"tv{n}", "name": f"TV {n}"},
    )


async def _found(hass: HomeAssistant, *infos: ZeroconfServiceInfo, thetv: bool = False) -> list[dict]:
    """Zeroconf finds the TVs; THEtv's port answers (thetv=True) or not."""
    with patch.object(tv_scan, "PROBE_DELAYS", (0,)), patch.object(tv_scan, "thetv_answers", AsyncMock(return_value=thetv)):
        for info in infos:
            result = await hass.config_entries.flow.async_init(ENTRY_DOMAIN, context={"source": SOURCE_ZEROCONF}, data=info)
            assert result["type"] is FlowResultType.ABORT
        await hass.async_block_till_done()
    return [f for f in hass.config_entries.flow.async_progress() if f["step_id"] == "plain_tv_found"]


async def test_tv_without_thetv_gets_one_card(hass: HomeAssistant) -> None:
    cards = await _found(hass, android_tv(1, "Vardagsrum"), android_tv(2, "Sovrum"))
    assert len(cards) == 1
    assert cards[0]["context"]["title_placeholders"]["name"].endswith("(2)")
    scan = tv_scan.get(hass)
    assert [tv["name"] for tv in scan.visible()] == ["Sovrum", "Vardagsrum"]

    result = await hass.config_entries.flow.async_configure(cards[0]["flow_id"], {})
    assert result["step_id"] == "plain_tv"
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(cards[0]["flow_id"], {"next_step_id": "plain_tv_steps"})
    assert result["step_id"] == "plain_tv_steps"
    assert "Vardagsrum" in result["description_placeholders"]["tvs"]

    # Sovrum keeps its own home screen; Vardagsrum is asked about again in a week.
    sovrum = next(tv["key"] for tv in scan.visible() if tv["name"] == "Sovrum")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"never": [sovrum]})
    assert result["reason"] == "plain_tv_later"
    assert scan.visible() == []
    assert sovrum in scan.never
    assert len(scan.snoozed) == 1


async def test_tv_with_thetv_is_not_asked_about(hass: HomeAssistant) -> None:
    assert await _found(hass, android_tv(1), thetv=True) == []
    assert tv_scan.get(hass).visible() == []


async def test_thetv_started_stops_asking(hass: HomeAssistant) -> None:
    await _found(hass, android_tv(3))
    scan = tv_scan.get(hass)
    assert len(scan.visible()) == 1
    result = await hass.config_entries.flow.async_init(ENTRY_DOMAIN, context={"source": SOURCE_ZEROCONF}, data=thetv_tv(3))
    assert result["step_id"] == "tv_found"
    # Not asked to install any more; offered to be added instead (it runs THEtv already).
    assert [(t["key"], t["install"]["step"]) for t in scan.visible()] == [("tv-tv3", "ready")]
    assert scan.can_pair("tv-tv3")


async def test_panels_answer(hass: HomeAssistant) -> None:
    await _found(hass, android_tv(1), android_tv(2))
    scan = tv_scan.get(hass)
    first, second = (tv["key"] for tv in scan.visible())
    scan.later([first])
    scan.never_on([second])
    assert scan.public()["tvs"] == []
    assert scan.public()["url"].startswith("https://")


def test_names_and_keys() -> None:
    assert tv_scan.service_name("Vardagsrum TV._androidtvremote2._tcp.local.") == "Vardagsrum TV"
    assert tv_scan.key_for("Vardagsrum TV", {"bt": "AA:BB"}) == "plaintv-aa:bb"
    assert tv_scan.key_for("Vardagsrum TV", {}) == "plaintv-vardagsrum tv"
