"""Test-Setup mit pytest-homeassistant-custom-component."""

import pytest

from custom_components.pv_amortisation.const import DOMAIN

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture
def ha(recorder_mock, enable_custom_integrations):
    """Recorder muss vor hass starten, danach Custom Integrations freischalten."""
    yield


@pytest.fixture(autouse=True)
def database_folder(tmp_path, monkeypatch):
    """Datenbankdateien nicht im gemeinsamen Testordner von Home Assistant ablegen."""
    def path(hass, entry_id):
        return tmp_path / f"{DOMAIN}.{entry_id}.db"

    monkeypatch.setattr("custom_components.pv_amortisation.database_path", path)
    monkeypatch.setattr("custom_components.pv_amortisation.coordinator.database_path", path)
    return tmp_path
