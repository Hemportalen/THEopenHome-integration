"""A panel's Thread border router is added to Home Assistant's OTBR integration."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.panels.thread import async_add_border_router


async def test_adds_border_router(hass: HomeAssistant) -> None:
    init = AsyncMock(return_value={"type": FlowResultType.CREATE_ENTRY})
    with patch.object(hass.config_entries.flow, "async_init", init):
        assert await async_add_border_router(hass, "panel-kok", "10.0.60.21")
    init.assert_awaited_once()
    assert init.await_args.args == ("otbr",)
    assert init.await_args.kwargs["data"] == {"url": "http://10.0.60.21:8081"}


async def test_already_added_is_left_alone(hass: HomeAssistant) -> None:
    MockConfigEntry(domain="otbr", data={"url": "http://10.0.60.21:8081"}).add_to_hass(hass)
    init = AsyncMock()
    with patch.object(hass.config_entries.flow, "async_init", init):
        assert await async_add_border_router(hass, "panel-kok", "10.0.60.21")
    init.assert_not_awaited()


async def test_not_reachable_yet(hass: HomeAssistant) -> None:
    init = AsyncMock(return_value={"type": FlowResultType.FORM, "flow_id": "x", "errors": {"base": "cannot_connect"}})
    with patch.object(hass.config_entries.flow, "async_init", init), patch.object(
        hass.config_entries.flow, "async_abort"
    ) as abort:
        assert not await async_add_border_router(hass, "panel-kok", "10.0.60.21")
    abort.assert_called_once_with("x")
