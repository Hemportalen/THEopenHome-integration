"""A panel's Bluetooth proxy is added to Home Assistant's ESPHome with the key the panel made."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.panels.bt_proxy import async_add_bt_proxy
from custom_components.thesmarthome.panels.device import PanelDevice

KEY = "c2VjcmV0LWtleS1mb3ItdGhlLXBhbmVsLXByb3h5LTAwMDA="


def _flow(*results: dict) -> tuple[AsyncMock, AsyncMock]:
    init = AsyncMock(return_value={"type": FlowResultType.FORM, "flow_id": "f", "step_id": "user"})
    configure = AsyncMock(side_effect=list(results))
    return init, configure


async def test_adds_the_proxy_with_its_key(hass: HomeAssistant) -> None:
    init, configure = _flow(
        {"type": FlowResultType.FORM, "flow_id": "f", "step_id": "encryption_key"},
        {"type": FlowResultType.CREATE_ENTRY},
    )
    flows = hass.config_entries.flow
    with patch.object(flows, "async_init", init), patch.object(flows, "async_configure", configure):
        assert await async_add_bt_proxy(hass, "panel-kok", "10.0.60.21", KEY)
    assert init.await_args.args == ("esphome",) and init.await_args.kwargs["context"] == {"source": "user"}
    assert [c.args for c in configure.await_args_list] == [
        ("f", {"host": "10.0.60.21", "port": 6053}),
        ("f", {"noise_psk": KEY}),
    ]


async def test_already_added_is_left_alone(hass: HomeAssistant) -> None:
    MockConfigEntry(domain="esphome", data={"host": "10.0.60.21", "port": 6053}).add_to_hass(hass)
    init = AsyncMock()
    with patch.object(hass.config_entries.flow, "async_init", init):
        assert await async_add_bt_proxy(hass, "panel-kok", "10.0.60.21", KEY)
    init.assert_not_awaited()


async def test_not_reachable_leaves_no_card(hass: HomeAssistant) -> None:
    init, configure = _flow({"type": FlowResultType.FORM, "flow_id": "f", "step_id": "user", "errors": {"base": "connection_error"}})
    flows = hass.config_entries.flow
    with patch.object(flows, "async_init", init), patch.object(flows, "async_configure", configure), patch.object(flows, "async_abort") as abort:
        assert not await async_add_bt_proxy(hass, "panel-kok", "10.0.60.21", KEY)
    abort.assert_called_once_with("f")


async def test_agent_report_adds_it_once(hass: HomeAssistant) -> None:
    device = PanelDevice(hass, "panel-kok")
    add = AsyncMock(side_effect=[False, True])
    state = {"ip": "10.0.60.21", "bt_proxy": True, "bt_key": KEY}
    with patch("custom_components.thesmarthome.panels.bt_proxy.async_add_bt_proxy", add):
        # Without a key (an agent from before 0.5.0), nothing is tried.
        device._on_state(SimpleNamespace(payload=json.dumps({**state, "bt_key": None})))
        await hass.async_block_till_done()
        add.assert_not_awaited()
        # Not reachable yet: tried again with the next report, then not again.
        for _ in range(3):
            device._on_state(SimpleNamespace(payload=json.dumps(state)))
            await hass.async_block_till_done()
    assert add.await_count == 2
    assert add.await_args.args[1:] == ("panel-kok", "10.0.60.21", KEY)
