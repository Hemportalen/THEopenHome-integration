"""Adding a panel: by hand and when found on the network."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import SOURCE_DHCP, SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from custom_components.thesmarthome.panels.const import DOMAIN, ENTRY_DOMAIN
from custom_components.thesmarthome.panels.installer import InstallError


async def _start(hass: HomeAssistant, kind: str):  # noqa: ANN202
    """Settings > Devices & services > THEsmartHome > Add device: a wall panel or a THEtv."""
    from homeassistant.config_entries import ConfigEntryDisabler
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    # The house is there (disabled, so it is not set up here).
    MockConfigEntry(domain=ENTRY_DOMAIN, data={"kind": "house"}, disabled_by=ConfigEntryDisabler.USER).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(ENTRY_DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "add"
    return await hass.config_entries.flow.async_configure(result["flow_id"], {"kind": kind})


async def _finish(hass: HomeAssistant, result):  # noqa: ANN001, ANN202
    """Run the install progress step to its end (a mocked install may already be done)."""
    while result["type"] is FlowResultType.SHOW_PROGRESS:
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
    return result


async def test_add_by_address(hass: HomeAssistant, mock_install: AsyncMock) -> None:
    result = await _start(hass, "panel")
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"host": "Kitchen-Panel.local", "username": "pi", "password": "secret"},
    )
    with patch("custom_components.thesmarthome.panels.async_setup_panel_entry", return_value=True):
        result = await _finish(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Kitchen panel"
    assert result["data"] == {
        "kind": "panel",
        "panel_id": "kitchen-panel",
        "host": "Kitchen-Panel.local",
        "mac": "2c:cf:67:00:00:01",
        "host_key": "SHA256:abc",
    }
    assert "password" not in result["data"]
    mock_install.assert_awaited_once()
    assert mock_install.await_args.args[1:] == ("Kitchen-Panel.local", "pi", "secret", "kitchen-panel")


async def test_wrong_password_asks_again(hass: HomeAssistant) -> None:
    result = await _start(hass, "panel")
    with patch(
        "custom_components.thesmarthome.panels.config_flow.async_install",
        side_effect=InstallError("invalid_auth"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"host": "10.0.50.21", "username": "pi", "password": "nope"}
        )
        result = await _finish(hass, result)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "credentials"
    assert result["errors"] == {"base": "invalid_auth"}


async def test_install_failure_aborts_with_log(hass: HomeAssistant) -> None:
    result = await _start(hass, "panel")
    with patch(
        "custom_components.thesmarthome.panels.config_flow.async_install",
        side_effect=InstallError("install_failed", "E: Unable to locate package cage"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"host": "10.0.50.21", "username": "pi", "password": "pw"}
        )
        result = await _finish(hass, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "install_failed"
    assert "cage" in result["description_placeholders"]["detail"]


async def test_found_on_network(hass: HomeAssistant, mock_install: AsyncMock) -> None:
    info = DhcpServiceInfo(ip="10.0.50.22", hostname="panel-entre", macaddress="2ccf67000002")
    result = await hass.config_entries.flow.async_init(ENTRY_DOMAIN, context={"source": SOURCE_DHCP}, data=info)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "panel_found"
    # One panel found: opening the card goes straight to the login.
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "credentials"
    assert result["description_placeholders"] == {"host": "10.0.50.22", "name": "Panel entre"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Entré", "username": "pi", "password": "pw"}
    )
    with patch("custom_components.thesmarthome.panels.async_setup_panel_entry", return_value=True):
        result = await _finish(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Entré"
    assert result["data"]["panel_id"] == "panel-entre"
    assert result["data"]["host"] == "10.0.50.22"


async def test_found_again_updates_address(hass: HomeAssistant, mock_install: AsyncMock) -> None:
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(domain=ENTRY_DOMAIN, unique_id="panel-entre", data={"kind": "panel", "panel_id": "panel-entre", "host": "10.0.50.22"})
    entry.add_to_hass(hass)
    info = DhcpServiceInfo(ip="10.0.50.99", hostname="panel-entre", macaddress="2ccf67000002")
    with patch("custom_components.thesmarthome.panels.async_setup_panel_entry", return_value=True):
        result = await hass.config_entries.flow.async_init(ENTRY_DOMAIN, context={"source": SOURCE_DHCP}, data=info)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data["host"] == "10.0.50.99"


async def test_install_again_keeps_the_panel(hass: HomeAssistant, mock_install: AsyncMock) -> None:
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(
        domain=ENTRY_DOMAIN,
        unique_id="panel-kok",
        title="Kök",
        data={"kind": "panel", "panel_id": "panel-kok", "host": "10.0.50.21", "mac": "2c:cf:67:00:00:01", "host_key": "SHA256:old"},
    )
    entry.add_to_hass(hass)
    with patch("custom_components.thesmarthome.panels.async_setup_panel_entry", return_value=True):
        result = await entry.start_reconfigure_flow(hass)
        assert result["step_id"] == "panel_reconfigure"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"host": "10.0.50.22", "username": "pi", "password": "secret"}
        )
        result = await _finish(hass, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["host"] == "10.0.50.22"
    assert entry.data["host_key"] == "SHA256:abc"
    assert entry.data["panel_id"] == "panel-kok"
    assert "password" not in entry.data
    assert mock_install.await_args.args[1:] == ("10.0.50.22", "pi", "secret", "panel-kok")


async def test_tv_found_on_the_network(hass: HomeAssistant, aioclient_mock, hass_owner_user) -> None:  # noqa: ANN001
    """A THEtv TV: found by zeroconf, the code on its screen, its room, and its power button."""
    from homeassistant.config_entries import SOURCE_ZEROCONF
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

    from custom_components.thesmarthome.panels.tvs import DATA_TVS

    hass.config.internal_url = "http://192.168.1.10:8123"
    area = ar.async_get(hass).async_create("Vardagsrum")
    aioclient_mock.post("http://192.168.1.40:4940/api/ha/pair/start", json={"id": "ab12cd34", "name": "Vardagsrum"})
    sent = {}

    async def finish(method, url, data):  # noqa: ANN001, ANN202
        sent.update(data)
        from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

        return AiohttpClientMockResponse(method, url, json={"ok": data["code"] == "123456"})

    aioclient_mock.post("http://192.168.1.40:4940/api/ha/pair/finish", side_effect=finish)
    info = ZeroconfServiceInfo(
        ip_address=__import__("ipaddress").ip_address("192.168.1.40"), ip_addresses=[], port=4940, hostname="thetv-app.local.",
        type="_thetv._tcp.local.", name="Vardagsrum._thetv._tcp.local.", properties={"id": "ab12cd34", "name": "Vardagsrum"},
    )
    with patch("custom_components.thesmarthome.panels.async_setup_panel_entry", return_value=True):
        await __import__("homeassistant.setup", fromlist=["x"]).async_setup_component(hass, "http", {})
        from custom_components.thesmarthome.panels import _async_setup_shared

        await _async_setup_shared(hass)
        result = await hass.config_entries.flow.async_init(ENTRY_DOMAIN, context={"source": SOURCE_ZEROCONF}, data=info)
        assert result["step_id"] == "tv_found"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        assert result["step_id"] == "tv_pair"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "000000", "room": area.id})
        assert result["errors"] == {"base": "wrong_code"}
        tvs = hass.data[DOMAIN][DATA_TVS]
        # Two IR transmitters: the one in the TV's room comes first, and is chosen.
        emitters = [
            {"id": "infrared.kok_ir", "name": "Kök IR", "room": "kok", "roomName": "Kök", "receiver": None},
            {"id": "infrared.vardagsrum_ir", "name": "Vardagsrum IR", "room": area.id, "roomName": "Vardagsrum",
             "receiver": {"id": "infrared.vardagsrum_ir_rx", "name": "Vardagsrum IR", "same": True}},
        ]
        with patch.object(tvs, "ir_devices", return_value={"supported": True, "emitters": emitters, "receivers": []}):
            result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "123456", "room": area.id})
            assert result["step_id"] == "tv_power"
            assert sent["base"] == "http://192.168.1.10:8123" and sent["token"]
            emitter = next(k for k in result["data_schema"].schema if k == "emitter")
            assert emitter.default() == "infrared.vardagsrum_ir"
            # A transmitter with no receiver anywhere cannot learn.
            result = await hass.config_entries.flow.async_configure(result["flow_id"], {"emitter": "infrared.kok_ir"})
            assert result["errors"] == {"emitter": "no_receiver"}
            result = await hass.config_entries.flow.async_configure(result["flow_id"], {"emitter": "infrared.vardagsrum_ir"})
        assert result["step_id"] == "tv_learn_ready"
        assert tvs.tvs["ab12cd34"]["emitter"] == "infrared.vardagsrum_ir"

        async def learned(tv_id, receiver):  # noqa: ANN001, ANN202
            tvs.tvs[tv_id]["code"] = {"kind": "learned", "timings": [1, -1], "modulation": 38000}
            return True

        with patch.object(tvs, "learn", side_effect=learned) as learn:
            result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
            if result["type"] is FlowResultType.SHOW_PROGRESS:
                await hass.async_block_till_done()
                result = await hass.config_entries.flow.async_configure(result["flow_id"])
        learn.assert_called_once_with("ab12cd34", "infrared.vardagsrum_ir_rx")
        # Try it right away: off, and on again.
        assert result["type"] is FlowResultType.MENU and result["step_id"] == "tv_check"
        with patch.object(tvs, "test", return_value=True) as test:
            result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "tv_test"})
            if result["type"] is FlowResultType.SHOW_PROGRESS:
                await hass.async_block_till_done()
                result = await hass.config_entries.flow.async_configure(result["flow_id"])
        test.assert_called_once_with("ab12cd34")
        assert result["step_id"] == "tv_tested"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "tv_finish"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "THEtv Vardagsrum"
    assert result["data"]["tv_id"] == "ab12cd34" and result["data"]["room"] == area.id
    # The TV's own login: a long-lived token for the THEtv user, removed with the TV.
    token = hass.auth.async_get_refresh_token(result["data"]["token_id"])
    assert token and token.user.name == "THEtv" and not token.user.is_admin
    assert hass.data[DOMAIN][DATA_TVS].tvs["ab12cd34"]["code"]["kind"] == "learned"


async def test_tv_power_paired_again(hass: HomeAssistant) -> None:
    """A TV that is added: Reconfigure pairs its power button again, starting from its IR transmitter;
    Skip keeps what it has."""
    from homeassistant.config_entries import SOURCE_RECONFIGURE
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.thesmarthome.panels.tvs import DATA_TVS

    entry = MockConfigEntry(domain=ENTRY_DOMAIN, title="THEtv Sovrum", unique_id="tv-ef56",
                            data={"kind": "tv", "tv_id": "ef56", "host": "192.168.1.41", "port": 4940})
    entry.add_to_hass(hass)
    await __import__("homeassistant.setup", fromlist=["x"]).async_setup_component(hass, "http", {})
    from custom_components.thesmarthome.panels import _async_setup_shared

    await _async_setup_shared(hass)
    tvs = hass.data[DOMAIN][DATA_TVS]
    tvs.tvs["ef56"] = {"emitter": "infrared.sovrum_ir", "code": {"kind": "learned", "timings": [1, -1]}}
    emitters = [
        {"id": "infrared.kok_ir", "name": "Kök IR", "room": None, "roomName": "", "receiver": None},
        {"id": "infrared.sovrum_ir", "name": "Sovrum IR", "room": None, "roomName": "",
         "receiver": {"id": "infrared.sovrum_ir", "name": "Sovrum IR", "same": True}},
    ]
    with patch.object(tvs, "ir_devices", return_value={"supported": True, "emitters": emitters, "receivers": []}):
        result = await hass.config_entries.flow.async_init(
            ENTRY_DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
        )
        assert result["step_id"] == "tv_power"
        emitter = next(k for k in result["data_schema"].schema if k == "emitter")
        assert emitter.default() == "infrared.sovrum_ir"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"emitter": "none"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "tv_power_saved"
    assert tvs.tvs["ef56"]["code"]["kind"] == "learned"


async def test_many_panels_share_one_card(hass: HomeAssistant, mock_install: AsyncMock) -> None:
    """Three panels found: one card, one login, all installed, one entry each."""
    flows = hass.config_entries.flow
    first = await flows.async_init(
        ENTRY_DOMAIN, context={"source": SOURCE_DHCP},
        data=DhcpServiceInfo(ip="10.0.50.21", hostname="kok-panel", macaddress="2ccf67000001"),
    )
    assert first["step_id"] == "panel_found"
    for n, name in ((2, "hall-panel"), (3, "sovrum-panel")):
        other = await flows.async_init(
            ENTRY_DOMAIN, context={"source": SOURCE_DHCP},
            data=DhcpServiceInfo(ip=f"10.0.50.2{n}", hostname=name, macaddress=f"2ccf6700000{n}"),
        )
        assert other["reason"] == "already_in_progress"
    cards = flows.async_progress_by_handler(ENTRY_DOMAIN)
    assert len(cards) == 1
    assert cards[0]["context"]["title_placeholders"]["name"].endswith("(3)")

    result = await flows.async_configure(first["flow_id"], {})
    assert result["step_id"] == "panel_pick"
    result = await flows.async_configure(first["flow_id"], {"panels": ["kok-panel", "hall-panel"]})
    assert result["step_id"] == "credentials_many"
    result = await flows.async_configure(first["flow_id"], {"username": "pi", "password": "pw"})
    with patch("custom_components.thesmarthome.panels.async_setup_panel_entry", return_value=True):
        result = await _finish(hass, result)
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_install.await_count == 2
    entries = {e.unique_id: e for e in hass.config_entries.async_entries(ENTRY_DOMAIN)}
    assert set(entries) == {"kok-panel", "hall-panel"}
    assert all("name" not in e.data for e in entries.values())
    assert entries["hall-panel"].data["host"] == "10.0.50.22"


async def test_some_panels_fail(hass: HomeAssistant) -> None:
    """One panel installs, one does not: the one that did is added, and the result says which failed."""
    from custom_components.thesmarthome.panels.installer import InstallResult

    async def install(hass, host, user, password, panel_id):  # noqa: ANN001, ANN202
        if panel_id == "hall-panel":
            raise InstallError("install_failed")
        return InstallResult(host_key="SHA256:abc", mac=None, log_tail="")

    flows = hass.config_entries.flow
    first = await flows.async_init(
        ENTRY_DOMAIN, context={"source": SOURCE_DHCP},
        data=DhcpServiceInfo(ip="10.0.50.21", hostname="kok-panel", macaddress="2ccf67000001"),
    )
    await flows.async_init(
        ENTRY_DOMAIN, context={"source": SOURCE_DHCP},
        data=DhcpServiceInfo(ip="10.0.50.22", hostname="hall-panel", macaddress="2ccf67000002"),
    )
    result = await flows.async_configure(first["flow_id"], {})
    result = await flows.async_configure(first["flow_id"], {"panels": ["kok-panel", "hall-panel"]})
    with patch("custom_components.thesmarthome.panels.config_flow.async_install", side_effect=install), patch(
        "custom_components.thesmarthome.panels.async_setup_panel_entry", return_value=True
    ):
        result = await flows.async_configure(first["flow_id"], {"username": "pi", "password": "pw"})
        result = await _finish(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "kok-panel"
    assert "hall" in result["description_placeholders"]["failed"].lower()


async def test_many_tvs_share_one_card(hass: HomeAssistant, aioclient_mock) -> None:  # noqa: ANN001
    """Two TVs found: one card, then each TV shows its own code in turn."""
    from ipaddress import ip_address

    from homeassistant.config_entries import SOURCE_ZEROCONF
    from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

    def tv(n: int) -> ZeroconfServiceInfo:
        return ZeroconfServiceInfo(
            ip_address=ip_address(f"192.168.1.4{n}"), ip_addresses=[], port=4940, hostname=f"thetv{n}.local.",
            type="_thetv._tcp.local.", name=f"TV{n}._thetv._tcp.local.", properties={"id": f"tv{n}", "name": f"TV {n}"},
        )

    aioclient_mock.post("http://192.168.1.41:4940/api/ha/pair/start", json={"id": "tv1", "name": "TV 1"})
    flows = hass.config_entries.flow
    first = await flows.async_init(ENTRY_DOMAIN, context={"source": SOURCE_ZEROCONF}, data=tv(1))
    assert first["step_id"] == "tv_found"
    second = await flows.async_init(ENTRY_DOMAIN, context={"source": SOURCE_ZEROCONF}, data=tv(2))
    assert second["reason"] == "already_in_progress"
    result = await flows.async_configure(first["flow_id"], {})
    assert result["step_id"] == "tv_pick"
    assert result["description_placeholders"]["count"] == "2"
    result = await flows.async_configure(first["flow_id"], {"tvs": ["tv-tv1", "tv-tv2"]})
    assert result["step_id"] == "tv_pair"
    assert result["description_placeholders"]["name"] == "TV 1"
