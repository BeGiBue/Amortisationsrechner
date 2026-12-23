"""Tests zu Issue #5: Home Assistant 2027.1, kleine Ersparnis, falsch gelesene Preise."""

from __future__ import annotations

from datetime import date, timedelta
import math
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.pv_amortisation import calc
from custom_components.pv_amortisation.energy_source import async_get_energy_stats

from .test_integration import _import_mean, _value
from .test_nacharbeit import PER_HOUR, _base, _entry, _total

CT = {"unit_of_measurement": "ct/kWh"}
EUR = {"unit_of_measurement": "€/kWh"}
MANAGER = "homeassistant.components.energy.data.async_get_manager"


def _since() -> str:
    return (dt_util.now() - timedelta(days=10)).date().isoformat()


def _dashboard(data):
    async def manager(hass):
        return SimpleNamespace(data=data)

    return patch(MANAGER, manager)


# ---------------------------------------------------------- 1 Dashboard-Format

OLD_FORMAT = {
    "energy_sources": [
        {"type": "solar", "stat_energy_from": "sensor.pv"},
        {"type": "grid", "stat_energy_from": "sensor.grid_in", "stat_energy_to": "sensor.grid_out"},
        {"type": "battery", "stat_energy_from": "sensor.bat_out", "stat_energy_to": "sensor.bat_in"},
        {"type": "home", "stat_energy_to": "sensor.house"},
        {"type": "gas", "stat_energy_from": "sensor.gas"},
        {"type": "water", "stat_energy_from": "sensor.water"},
    ]
}
NEW_FORMAT = {
    "sources": [
        {"resource": "electricity", "type": "production", "stat_energy_from": "sensor.pv"},
        {"resource": "electricity", "type": "meter",
         "stat_energy_from": "sensor.grid_in", "stat_energy_to": "sensor.grid_out"},
        {"resource": "electricity", "type": "storage",
         "stat_energy_from": "sensor.bat_out", "stat_energy_to": "sensor.bat_in"},
        {"resource": "electricity", "type": "home", "stat_energy_to": "sensor.house"},
        {"resource": "gas", "type": "meter", "stat_energy_from": "sensor.gas"},
        {"resource": "water", "type": "meter", "stat_energy_from": "sensor.water"},
        {"resource": "heat", "type": "meter", "stat_energy_from": "sensor.heat"},
    ],
    "devices": [],
    "fixed_costs": [],
}


@pytest.mark.parametrize("data", [OLD_FORMAT, NEW_FORMAT], ids=["bis_2026_12", "ab_2027_1"])
async def test_dashboard_formats(hass: HomeAssistant, data) -> None:
    """Beide Formate ergeben dieselben Zähler, Gas/Wasser/Wärme zählen nicht mit."""
    with _dashboard(data):
        stats = await async_get_energy_stats(hass)
    assert stats.solar == ["sensor.pv"]
    assert [f.stat_energy for f in stats.grid_import] == ["sensor.grid_in"]
    assert [f.stat_energy for f in stats.grid_export] == ["sensor.grid_out"]
    assert stats.battery_discharge == ["sensor.bat_out"]
    assert stats.battery_charge == ["sensor.bat_in"]
    assert stats.home == "sensor.house"


async def test_new_dashboard_format_end_to_end(ha, hass: HomeAssistant) -> None:
    """Mit dem Format ab 2027.1 stimmt die Ersparnis."""
    await _base(hass, 48)
    new = {"sources": [s for s in NEW_FORMAT["sources"] if s["type"] not in ("storage", "home")]}
    with _dashboard(new):
        await _entry(hass)
    assert _total(hass) == pytest.approx(48 * PER_HOUR, abs=0.01)


# ------------------------------------------------------- 2 Sehr kleine Ersparnis


def test_payback_date_beyond_year_9999_is_unknown() -> None:
    assert calc.payback_date({"2026-12-01": 0.0001}, 0, 16836, date(2026, 12, 1)) is None
    assert calc.payback_date({"2026-12-01": 1.0}, 0, 1e300, date(2026, 12, 1)) is None


async def test_tiny_savings_do_not_block_setup(ha, hass: HomeAssistant) -> None:
    """Winzige Ersparnis: nur das Datum ist unbekannt, auch nach einem Neuladen."""
    await _base(hass, 2)
    entry = await _entry(hass, investment=1_000_000_000)
    assert _value(hass, "payback_date").state == "unknown"
    assert _total(hass) == pytest.approx(2 * PER_HOUR, abs=0.01)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert _total(hass) == pytest.approx(2 * PER_HOUR, abs=0.01)


# ------------------------------------------------------------------- 3 Preise


async def test_unit_change_with_old_statistics(ha, hass: HomeAssistant, freezer) -> None:
    """Statistik noch in €/kWh, Sensor liefert inzwischen ct/kWh: 25 ct bleiben 25 ct."""
    now = dt_util.utcnow()
    start = await _base(hass, 48)
    # Statistik endet vor Beginn der Rechnung, trägt aber weiter die alte Einheit
    _import_mean(hass, "sensor.preis", "€/kWh", 0.25, start - timedelta(hours=100))
    freezer.move_to(start - timedelta(minutes=5))
    hass.states.async_set("sensor.preis", "25", CT)
    freezer.move_to(now)
    await async_wait_recording_done(hass)
    entry = await _entry(hass, price_import_entity="sensor.preis", price_from=_since())
    assert _total(hass) == pytest.approx(48 * (0.6 * 0.25 + 0.032), abs=0.01)
    assert set(entry.runtime_data._prices["import"].values()) == {0.25}


async def test_unit_change_within_history(ha, hass: HomeAssistant, freezer) -> None:
    """Jeder Wert im Verlauf wird mit seiner damaligen Einheit umgerechnet."""
    now = dt_util.utcnow()
    start = await _base(hass, 48)
    freezer.move_to(start - timedelta(minutes=5))
    hass.states.async_set("sensor.preis", "0.25", EUR)
    freezer.move_to(start + timedelta(hours=24))
    hass.states.async_set("sensor.preis", "35", CT)
    freezer.move_to(now)
    await async_wait_recording_done(hass)
    await _entry(hass, price_import_entity="sensor.preis", price_from=_since())
    expected = 23 * (0.6 * 0.25 + 0.032) + 25 * (0.6 * 0.35 + 0.032)
    assert _total(hass) == pytest.approx(expected, abs=0.01)


async def test_statistics_use_their_own_unit(ha, hass: HomeAssistant) -> None:
    """Statistikwerte in €/kWh, aktueller Wert in ct/kWh: beide richtig gelesen."""
    start = await _base(hass, 48)
    _import_mean(hass, "sensor.preis", "€/kWh", 0.25, start)
    hass.states.async_set("sensor.preis", "25", CT)
    await async_wait_recording_done(hass)
    await _entry(hass, price_import_entity="sensor.preis", price_from=_since())
    assert _total(hass) == pytest.approx(48 * (0.6 * 0.25 + 0.032), abs=0.01)


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf", "unavailable", "abc"])
async def test_invalid_price_is_skipped(ha, hass: HomeAssistant, freezer, bad) -> None:
    """Ein ungültiger Wert ändert nichts, der Preis davor gilt weiter."""
    now = dt_util.utcnow()
    start = await _base(hass, 48)
    freezer.move_to(start - timedelta(minutes=5))
    hass.states.async_set("input_number.strompreis", "25", CT)
    freezer.move_to(start + timedelta(hours=24))
    hass.states.async_set("input_number.strompreis", bad, CT)
    freezer.move_to(now)
    await async_wait_recording_done(hass)
    entry = await _entry(hass, price_import_entity="input_number.strompreis", price_from=_since())
    expected = 48 * (0.6 * 0.25 + 0.032)
    assert _total(hass) == pytest.approx(expected, abs=0.01)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert _total(hass) == pytest.approx(expected, abs=0.01)


def test_convert_price_ignores_unreadable_unit() -> None:
    assert calc.convert_price(28, 5) == 0.28


def test_parse_number() -> None:
    assert calc.parse_number("0.25") == 0.25
    assert [calc.parse_number(v) for v in ("nan", "inf", "x", None, math.nan)] == [None] * 5


@pytest.mark.parametrize(
    "damage",
    [
        {"daily": {"2026-12-01": None}},
        {"daily": {"kein Datum": 1.0}},
        {"daily": []},
        {"processed_until": "gestern"},
        {"source_counts": None},
        {"signature": None},
        {"installed_at": None},
    ],
    ids=lambda d: f"{next(iter(d))}-{str(next(iter(d.values())))[:12]}",
)
async def test_damaged_state_is_rebuilt(ha, hass: HomeAssistant, damage) -> None:
    """Beschädigter Rechenstand: komplett neu rechnen statt Einrichtungsfehler."""
    await _base(hass, 48)
    entry = await _entry(hass)
    coordinator = entry.runtime_data
    await coordinator._store.async_save({**coordinator._state, **damage})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert _total(hass) == pytest.approx(48 * PER_HOUR, abs=0.01)


async def test_damaged_price_file_keeps_valid_entries(ha, hass: HomeAssistant) -> None:
    """Ungültige gemerkte Preise fallen weg, gültige bleiben."""
    start = await _base(hass, 48)
    entry = await _entry(hass, price_import_entity="input_number.weg", price_from=_since())
    good = str(int(start.timestamp()))
    await entry.runtime_data._price_store.async_save(
        {"import": {good: 0.2, "abc": 0.3, "3600": None}, "export": "kaputt"}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data._prices["import"][good] == 0.2
    assert "abc" not in entry.runtime_data._prices["import"]
    assert entry.runtime_data._prices["export"] == {}


def test_valid_state_from_050_is_accepted() -> None:
    """Rechenstände aus 0.5.0 bleiben gültig, es wird nicht neu gerechnet."""
    assert calc.is_valid_state({
        "installed_at": 1766100000.0, "signature": "abc", "processed_until": 1766130000.0,
        "complete": True, "daily": {"2026-12-19": 0.35}, "last_import_price": None,
        "last_export_price": None, "source_counts": {"self_house": 3},
        "history_start": 1761951600.0, "house_entity": "sensor.x", "house_first": 1761951600.0,
    })
