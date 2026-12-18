"""Fixtures for THEhomeDisplay."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.thesmarthome.panels.installer import InstallResult


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/ in every test."""


@pytest.fixture
def mock_install() -> Generator[AsyncMock]:
    with patch(
        "custom_components.thesmarthome.panels.config_flow.async_install",
        return_value=InstallResult(host_key="SHA256:abc", mac="2c:cf:67:00:00:01", log_tail="Done"),
    ) as mock:
        yield mock
