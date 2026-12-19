"""End-to-End: Recorder-Statistik + Energie-Dashboard -> Sensoren."""

from __future__ import annotations

from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.energy.data import async_get_manager
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.pv_amortisation.const import DOMAIN

HOURS = 48
# Pro Stunde: 1 kWh PV, 0,4 kWh Einspeisung, 0,5 kWh Bezug, Festpreis 0,30 €/kWh,
# Vergütung 0,08 €/kWh -> Eigenverbrauch 0,6 kWh.
PER_HOUR_DASHBOARD = 0.6 * 0.30 + 0.4 * 0.08  # 0,212 €
PER_HOUR_SENSOR = 0.6 * 0.25 + 0.4 * 0.08  # 0,182 € (Tibber 25 ct, Einspeisung fix)

LEGACY = {
    "type": "grid",
    "flow_from": [{"stat_energy_from": "sensor.grid_in", "stat_cost": "sensor.grid_cost",
                   "entity_energy_price": None, "number_energy_price": None}],
    "flow_to": [{"stat_energy_to": "sensor.grid_out", "stat_compensation": "sensor.grid_comp",
                 "entity_energy_price": None, "number_energy_price": None}],
    "cost_adjustment_day": 0,
}
UNIFIED = {
    "type": "grid",
    "stat_energy_from": "sensor.grid_in", "stat_energy_to": "sensor.grid_out",
    "stat_cost": "sensor.grid_cost", "stat_compensation": "sensor.grid_comp",
    "entity_energy_price": None, "number_energy_price": None,
    "entity_energy_price_export": None, "number_energy_price_export": None,
    "cost_adjustment_day": 0,
}


def _import_sum(hass, stat_id, unit, unit_class, per_hour, start):
    meta = {
        "mean_type": StatisticMeanType.NONE, "has_sum": True, "name": None,
        "source": "recorder", "statistic_id": stat_id,
        "unit_class": unit_class, "unit_of_measurement": unit,
    }
    # Zeile 0 ist der Nullpunkt, danach HOURS Stunden mit je `per_hour`.
    rows = [
        {"start": start + timedelta(hours=i), "sum": per_hour * i, "state": per_hour * i}
        for i in range(HOURS + 1)
    ]
    async_import_statistics(hass, meta, rows)


def _import_mean(hass, stat_id, unit, value, start):
    meta = {
        "mean_type": StatisticMeanType.ARITHMETIC, "has_sum": False, "name": None,
        "source": "recorder", "statistic_id": stat_id,
        "unit_class": None, "unit_of_measurement": unit,
    }
    rows = [
        {"start": start + timedelta(hours=i), "mean": value, "min": value, "max": value}
        for i in range(HOURS + 1)
    ]
    async_import_statistics(hass, meta, rows)


def _start():
    return dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(hours=72)


async def _setup(
    hass: HomeAssistant, grid: dict, options: dict, version: int = 2, before=None,
    home: str | None = None,
) -> MockConfigEntry:
    start = _start()
    if before:
        await before(start)
    _import_sum(hass, "sensor.pv", "kWh", "energy", 1.0, start)
    _import_sum(hass, "sensor.grid_in", "kWh", "energy", 0.5, start)
    _import_sum(hass, "sensor.grid_out", "kWh", "energy", 0.4, start)
    _import_sum(hass, "sensor.grid_cost", "EUR", None, 0.15, start)
    _import_sum(hass, "sensor.grid_comp", "EUR", None, 0.032, start)
    # Hausverbrauch in Wh, damit auch die Umrechnung geprüft wird (1,1 kWh/h)
    _import_sum(hass, "sensor.house", "Wh", "energy", 1100.0, start)
    _import_mean(hass, "sensor.tibber", "ct/kWh", 25.0, start)
    hass.states.async_set("sensor.tibber", "25", {"unit_of_measurement": "ct/kWh"})
    await async_wait_recording_done(hass)

    manager = await async_get_manager(hass)
    sources = [{"type": "solar", "stat_energy_from": "sensor.pv"}, grid]
    if home:
        sources.append({"type": "home", "stat_energy_to": home})
    await manager.async_update({"energy_sources": sources})

    entry = MockConfigEntry(domain=DOMAIN, title="PV Amortisation", data={}, version=version,
                            options={"investment": 1000, "start_savings": 50,
                                     "price_import": 30, "price_export": 8, **options})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


def _value(hass, key):
    ent = er.async_get(hass)
    entity_id = next(
        e.entity_id for e in ent.entities.values()
        if e.platform == DOMAIN and e.unique_id.endswith(key)
    )
    return hass.states.get(entity_id)


@pytest.mark.parametrize("grid", [LEGACY, UNIFIED], ids=["legacy", "unified"])
async def test_dashboard_prices(ha, hass: HomeAssistant, grid) -> None:
    """Ohne Datum: ganze Historie mit Festpreis, Dashboard-Kosten werden ignoriert."""
    await _setup(hass, grid, {})
    total = _value(hass, "savings_total")
    assert float(total.state) == pytest.approx(50 + HOURS * PER_HOUR_DASHBOARD, abs=0.01)
    assert total.attributes["preisquellen_stunden"]["import_fixed"] >= HOURS
    assert float(_value(hass, "amortisation").state) == pytest.approx(
        (50 + HOURS * PER_HOUR_DASHBOARD) / 10, abs=0.01
    )
    assert _value(hass, "payback_date").state not in ("unknown", "unavailable")


async def test_own_sensor_from_date(ha, hass: HomeAssistant) -> None:
    """Datum vor der Historie: Tibber-Sensor (ct/kWh) gewinnt für alle Stunden."""
    since = (dt_util.now() - timedelta(days=10)).date().isoformat()
    await _setup(hass, LEGACY, {"price_import_entity": "sensor.tibber", "price_from": since})
    total = _value(hass, "savings_total")
    assert float(total.state) == pytest.approx(50 + HOURS * PER_HOUR_SENSOR, abs=0.01)
    # +1: die Nullpunkt-Stunde (0 kWh) wird ebenfalls mit dem Sensorpreis bewertet
    assert total.attributes["preisquellen_stunden"]["import_sensor"] == HOURS + 1


async def test_recalculate_button_is_stable(ha, hass: HomeAssistant) -> None:
    """Neu berechnen liefert dasselbe Ergebnis (keine Doppelzählung)."""
    await _setup(hass, LEGACY, {})
    before = _value(hass, "savings_total").state
    button = _value(hass, "recalculate")
    await hass.services.async_call("button", "press", {"entity_id": button.entity_id}, blocking=True)
    await hass.async_block_till_done()
    assert _value(hass, "savings_total").state == before


async def test_no_solar_in_dashboard(ha, hass: HomeAssistant) -> None:
    """Einrichtungsdialog meldet fehlende PV-Anlage."""
    await async_get_manager(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "investment": 1000, "start_savings": 0, "price_import": 30, "price_export": 8,
    })
    assert result["errors"] == {"base": "no_solar"}


async def test_input_number_from_state_history(ha, hass: HomeAssistant, freezer) -> None:
    """input_number ohne Statistik: Preis kommt aus dem Zustandsverlauf."""
    now = dt_util.utcnow()

    async def history(start):
        attrs = {"unit_of_measurement": "ct/kWh"}
        freezer.move_to(start - timedelta(minutes=5))
        hass.states.async_set("input_number.strompreis", "30", attrs)
        freezer.move_to(start + timedelta(hours=24))
        hass.states.async_set("input_number.strompreis", "20", attrs)
        freezer.move_to(now)
        await async_wait_recording_done(hass)

    since = (dt_util.now() - timedelta(days=10)).date().isoformat()
    await _setup(hass, LEGACY, {"price_import_entity": "input_number.strompreis",
                                "price_from": since}, before=history)
    # Stunde i (1..48) trägt Energie; Preis zur Stundenmitte: i<24 -> 30 ct, sonst 20 ct
    expected = 50 + 23 * (0.6 * 0.30 + 0.032) + 25 * (0.6 * 0.20 + 0.032)
    assert float(_value(hass, "savings_total").state) == pytest.approx(expected, abs=0.01)


async def test_migration_v1_prices_to_cent(ha, hass: HomeAssistant) -> None:
    """Alte Einträge mit €/kWh werden auf ct/kWh umgestellt."""
    entry = await _setup(hass, LEGACY, {"price_import": 0.30, "price_export": 0.08}, version=1)
    assert entry.version == 2
    assert entry.options["price_import"] == pytest.approx(30)
    assert entry.options["price_export"] == pytest.approx(8)
    total = float(_value(hass, "savings_total").state)
    assert total == pytest.approx(50 + HOURS * PER_HOUR_DASHBOARD, abs=0.01)


async def test_config_flow_creates_entry(ha, hass: HomeAssistant) -> None:
    """Einrichtung mit Werten wie im echten Dialog (ct/kWh, Datum)."""
    manager = await async_get_manager(hass)
    await manager.async_update(
        {"energy_sources": [{"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY]}
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "investment": 16836, "commissioning_date": "2026-12-09", "start_savings": 0,
        "price_import": 28, "price_export": 7,
        "price_import_entity": "input_number.strompreis",
    })
    assert result["type"] == "create_entry"
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_feed_in_from_date(ha, hass: HomeAssistant) -> None:
    """Einspeisevergütung erst ab einem Tag in der Zukunft -> keine Vergütung."""
    tomorrow = (dt_util.now() + timedelta(days=1)).date().isoformat()
    await _setup(hass, LEGACY, {"feed_in_from": tomorrow})
    expected = 50 + HOURS * 0.6 * 0.30
    assert float(_value(hass, "savings_total").state) == pytest.approx(expected, abs=0.01)


async def test_house_consumption_mode(ha, hass: HomeAssistant) -> None:
    """Hausverbrauch aus dem Dashboard (Wh) − Netzbezug = 1,1 − 0,5 = 0,6 kWh."""
    await _setup(hass, LEGACY, {}, home="sensor.house")
    total = _value(hass, "savings_total")
    assert float(total.state) == pytest.approx(50 + HOURS * PER_HOUR_DASHBOARD, abs=0.01)
    assert total.attributes["preisquellen_stunden"]["self_house"] >= HOURS - 1
