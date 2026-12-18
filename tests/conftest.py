"""Fixtures for THEsmartHome tests."""

from unittest.mock import AsyncMock, patch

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


@pytest.fixture(autouse=True)
def own_config_dir(hass: HomeAssistant, tmp_path) -> None:
    """Each test installs into its own config folder, not the shared testing_config."""
    hass.config.config_dir = str(tmp_path)


@pytest.fixture(autouse=True)
def no_companions():
    """Setting up the house does not reach Met.no or the Supervisor (see test_companions.py)."""
    with patch("custom_components.thesmarthome.companions.async_run", new=AsyncMock()) as run:
        yield run
