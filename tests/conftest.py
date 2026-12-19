"""Test-Setup mit pytest-homeassistant-custom-component."""

import pytest

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture
def ha(recorder_mock, enable_custom_integrations):
    """Recorder muss vor hass starten, danach Custom Integrations freischalten."""
    yield
