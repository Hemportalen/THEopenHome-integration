"""Fixtures for THEopenHome tests."""

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable custom integrations in every test."""
    yield


@pytest.fixture(autouse=True)
async def core_components(hass: HomeAssistant) -> None:
    """The assistant needs conversation, which needs the homeassistant component (always there in a real install)."""
    assert await async_setup_component(hass, "homeassistant", {})
