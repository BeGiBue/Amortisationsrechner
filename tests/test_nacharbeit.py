"""Tests zu Issue #2: Nacharbeit nach der Prüfung von 0.4.0."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
import voluptuous as vol
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.energy.data import async_get_manager
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.pv_amortisation.const import DOMAIN
from custom_components.pv_amortisation.coordinator import PVAmortisationCoordinator

from .test_integration import LEGACY, _value

# Pro Stunde wie in test_integration: 1 kWh PV, 0,4 kWh Einspeisung, 0,5 kWh
# Bezug, Festpreise 0,30 €/kWh und 0,08 €/kWh -> 0,212 € je Stunde.
PER_HOUR = 0.6 * 0.30 + 0.4 * 0.08


def _import(hass, stat_id, unit, unit_class, start, hours, per_hour, skip=()):
    """Summenstatistik; Stunden in `skip` fehlen (Energie landet in der nächsten)."""
    meta = {
        "mean_type": StatisticMeanType.NONE, "has_sum": True, "name": None,
        "source": "recorder", "statistic_id": stat_id,
        "unit_class": unit_class, "unit_of_measurement": unit,
    }
    rows = [
        {"start": start + timedelta(hours=i), "sum": per_hour * i, "state": per_hour * i}
        for i in range(hours + 1)
        if i not in skip
    ]
    async_import_statistics(hass, meta, rows)


async def _base(hass, hours, skip_pv=(), house=None):
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(
        hours=hours + 24
    )
    _import(hass, "sensor.pv", "kWh", "energy", start, hours, 1.0, skip_pv)
    _import(hass, "sensor.grid_in", "kWh", "energy", start, hours, 0.5)
    _import(hass, "sensor.grid_out", "kWh", "energy", start, hours, 0.4)
    _import(hass, "sensor.grid_cost", "EUR", None, start, hours, 0.15)
    _import(hass, "sensor.grid_comp", "EUR", None, start, hours, 0.032)
    if house is not None:
        first_hour, skip, *rest = house
        per_hour = rest[0] if rest else 1.1
        meta_start = start + timedelta(hours=first_hour)
        _import(hass, "sensor.house", "kWh", "energy", meta_start, hours - first_hour, per_hour, skip)
    await async_wait_recording_done(hass)
    manager = await async_get_manager(hass)
    sources = [{"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY]
    if house is not None:
        sources.append({"type": "home", "stat_energy_to": "sensor.house"})
    await manager.async_update({"energy_sources": sources})
    return start


async def _entry(hass, **options) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="PV Amortisation", data={}, version=2,
                            options={"investment": 100000, "start_savings": 0,
                                     "price_import": 30, "price_export": 8, **options})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


def _total(hass) -> float:
    return float(_value(hass, "savings_total").state)


async def test_no_double_count_after_failed_chunk(ha, hass: HomeAssistant) -> None:
    """Punkt 1: Scheitert der zweite Monatsblock, zählt der Wiederholungslauf nichts doppelt."""
    hours = 40 * 24
    await _base(hass, hours)
    original = PVAmortisationCoordinator._async_fetch_hours
    calls = {"n": 0}

    async def flaky(self, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("Datenbank belegt")
        return await original(self, *args, **kwargs)

    with patch.object(PVAmortisationCoordinator, "_async_fetch_hours", flaky):
        entry = await _entry(hass)
        assert _value(hass, "savings_total").state == "unavailable"
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()

    assert calls["n"] >= 3
    assert _total(hass) == pytest.approx(hours * PER_HOUR, abs=0.05)


async def test_pv_gap_is_balanced(ha, hass: HomeAssistant) -> None:
    """Punkt 2: Fehlen 5 Stunden PV, stimmt die Summe trotzdem."""
    await _base(hass, 48, skip_pv=range(10, 15))
    await _entry(hass)
    assert _total(hass) == pytest.approx(48 * PER_HOUR, abs=0.01)


async def test_house_gap_is_balanced(ha, hass: HomeAssistant) -> None:
    """Punkt 2: Fehlen 5 Stunden Hausverbrauch, stimmt die Summe trotzdem."""
    await _base(hass, 48, house=(0, range(10, 15)))
    await _entry(hass)
    assert _total(hass) == pytest.approx(48 * PER_HOUR, abs=0.01)
    issues = ir.async_get(hass).issues
    assert not [i for i in issues if i[0] == DOMAIN]


async def test_house_sensor_starts_later(ha, hass: HomeAssistant) -> None:
    """Punkt 5: Vor der ersten Statistik des Hausverbrauchs gilt die PV-Formel, mit Meldung."""
    # Hausverbrauch 1,6 kWh/h -> Hausformel 1,1 kWh, PV-Formel 0,6 kWh je Stunde.
    # Erste Statistik-Zeile (Stunde 20) ist nur der Startwert.
    await _base(hass, 48, house=(20, (), 1.6))
    entry = await _entry(hass)
    expected = 20 * (0.6 * 0.30 + 0.032) + 28 * (1.1 * 0.30 + 0.032)
    assert _total(hass) == pytest.approx(expected, abs=0.01)
    counts = _value(hass, "savings_total").attributes["preisquellen_stunden"]
    assert counts["self_house"] == 28
    issues = [i for (d, k), i in ir.async_get(hass).issues.items()
              if d == DOMAIN and k.startswith(f"house_statistics_{entry.entry_id}")]
    assert len(issues) == 1
    issue = issues[0]
    assert issue.translation_key == "house_statistics"
    assert set(issue.translation_placeholders) == {"name", "since"}

    # Statistikbeginn wird zwischengespeichert, nicht bei jedem Lauf abgefragt
    calls = {"n": 0}
    original = PVAmortisationCoordinator._async_first_hour

    async def counting(self, ids):
        calls["n"] += 1
        return await original(self, ids)

    with patch.object(PVAmortisationCoordinator, "_async_first_hour", counting):
        await entry.runtime_data.async_refresh()
        await entry.runtime_data.async_refresh()
    assert calls["n"] == 0

    # Entfernen der Integration löscht den Hinweis
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert not [k for (d, k) in ir.async_get(hass).issues if d == DOMAIN]


async def test_prices_are_remembered(ha, hass: HomeAssistant, freezer) -> None:
    """Punkt 3: Nach einer Neuberechnung ohne Zustandsverlauf gilt der gemerkte Preis."""
    now = dt_util.utcnow()
    start = await _base(hass, 48)
    freezer.move_to(start - timedelta(minutes=5))
    hass.states.async_set("input_number.strompreis", "25", {"unit_of_measurement": "ct/kWh"})
    freezer.move_to(now)
    await async_wait_recording_done(hass)

    since = (dt_util.now() - timedelta(days=10)).date().isoformat()
    entry = await _entry(hass, price_import_entity="input_number.strompreis", price_from=since)
    expected = 48 * (0.6 * 0.25 + 0.4 * 0.08)
    assert _total(hass) == pytest.approx(expected, abs=0.01)

    # Recorder hat den Verlauf vergessen: Neuberechnung muss die gemerkten Preise nutzen
    async def no_history(self, *args, **kwargs):
        return [], []

    with patch.object(PVAmortisationCoordinator, "_async_state_steps", no_history):
        await entry.runtime_data.async_recalculate()
        await hass.async_block_till_done()
    assert _total(hass) == pytest.approx(expected, abs=0.01)


async def test_existing_state_recalculates_once_for_price_memory(
    ha, hass: HomeAssistant
) -> None:
    """Punkt 3: Fehlt das Preisgedächtnis, rechnet die Integration einmal neu und füllt es."""
    await _base(hass, 48)
    hass.states.async_set("input_number.strompreis", "25", {"unit_of_measurement": "ct/kWh"})
    await async_wait_recording_done(hass)
    entry = await _entry(hass, price_import_entity="input_number.strompreis")
    await entry.runtime_data._price_store.async_remove()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    attrs = _value(hass, "savings_total").attributes
    assert attrs["berechnung_laeuft"] is False
    assert _total(hass) == pytest.approx(48 * PER_HOUR, abs=0.01)


async def test_fixed_price_zero(ha, hass: HomeAssistant) -> None:
    """Strompreis 0 wird abgelehnt, Einspeisevergütung 0 ist erlaubt."""
    await _base(hass, 2)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    with pytest.raises(vol.Invalid):
        await hass.config_entries.flow.async_configure(result["flow_id"], {
            "investment": 1000, "start_savings": 0, "price_import": 0, "price_export": 8,
        })
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "investment": 1000, "start_savings": 0, "price_import": 30, "price_export": 0,
    })
    assert result["type"] == "create_entry"
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_old_state_is_recalculated_once(ha, hass: HomeAssistant) -> None:
    """Stand aus 0.4.0 (ohne 'complete') wird auch ohne Preis-Entität neu gerechnet."""
    await _base(hass, 48)
    entry = await _entry(hass)
    coordinator = entry.runtime_data
    # Alten, falschen Stand simulieren (z. B. Doppelzählung aus 0.4.0)
    state = coordinator._state
    state.pop("complete")
    state["daily"] = {k: v * 2 for k, v in state["daily"].items()}
    await coordinator._store.async_save(state)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _total(hass) == pytest.approx(48 * PER_HOUR, abs=0.01)
    assert entry.runtime_data._state["complete"] is True


async def test_price_memory_is_lean(ha, hass: HomeAssistant, freezer) -> None:
    """Gemerkt werden nur Preise ab 'Eigene Preise gelten ab' und nicht aus der Statistik."""
    now = dt_util.utcnow()
    start = await _base(hass, 48)
    freezer.move_to(start - timedelta(minutes=5))
    hass.states.async_set("input_number.strompreis", "25", {"unit_of_measurement": "ct/kWh"})
    freezer.move_to(now)
    await async_wait_recording_done(hass)
    own_from = (start + timedelta(hours=24)).astimezone(dt_util.get_default_time_zone())
    entry = await _entry(hass, price_import_entity="input_number.strompreis",
                         price_from=own_from.date().isoformat())
    memory = entry.runtime_data._prices["import"]
    own_from_ts = dt_util.start_of_local_day(own_from.date()).timestamp()
    assert memory and all(int(k) >= own_from_ts for k in memory)


async def test_price_change_applies_from_its_hour(ha, hass: HomeAssistant, freezer) -> None:
    """Freigabe 19.12.: Ein neuer Wert gilt ab der Stunde seiner Änderung (14:37 -> ab 14 Uhr)."""
    now = dt_util.utcnow()
    start = await _base(hass, 48)
    attrs = {"unit_of_measurement": "ct/kWh"}
    freezer.move_to(start - timedelta(minutes=5))
    hass.states.async_set("input_number.strompreis", "25", attrs)
    freezer.move_to(start + timedelta(hours=24, minutes=37))
    hass.states.async_set("input_number.strompreis", "35", attrs)
    freezer.move_to(now)
    await async_wait_recording_done(hass)
    since = (dt_util.now() - timedelta(days=10)).date().isoformat()
    await _entry(hass, price_import_entity="input_number.strompreis", price_from=since)
    # Stunden 1..23 zu 25 ct, ab Stunde 24 (Änderung um xx:37) zu 35 ct
    expected = 23 * (0.6 * 0.25 + 0.032) + 25 * (0.6 * 0.35 + 0.032)
    assert _total(hass) == pytest.approx(expected, abs=0.01)


async def test_unchanged_price_without_history_uses_current_value(
    ha, hass: HomeAssistant, freezer
) -> None:
    """Befund B1: Preis lange unverändert, Verlauf gelöscht -> aktueller Wert statt Festpreis."""
    now = dt_util.utcnow()
    start = await _base(hass, 48)
    freezer.move_to(start - timedelta(days=15))
    hass.states.async_set("input_number.strompreis", "25", {"unit_of_measurement": "ct/kWh"})
    freezer.move_to(now)
    await async_wait_recording_done(hass)

    async def no_history(self, *args, **kwargs):
        return [], []

    since = (dt_util.now() - timedelta(days=30)).date().isoformat()
    with patch.object(PVAmortisationCoordinator, "_async_state_steps", no_history):
        await _entry(hass, price_import_entity="input_number.strompreis", price_from=since)
    assert _total(hass) == pytest.approx(48 * (0.6 * 0.25 + 0.032), abs=0.01)


async def test_restart_without_history_carries_last_price(
    ha, hass: HomeAssistant, freezer
) -> None:
    """Nach Neustart (last_changed = jetzt) und ohne Verlauf gilt der zuletzt gemerkte Preis."""
    now = dt_util.utcnow()
    start = await _base(hass, 48)
    freezer.move_to(start - timedelta(minutes=5))
    hass.states.async_set("input_number.strompreis", "25", {"unit_of_measurement": "ct/kWh"})
    freezer.move_to(now)
    await async_wait_recording_done(hass)
    since = (dt_util.now() - timedelta(days=10)).date().isoformat()
    entry = await _entry(hass, price_import_entity="input_number.strompreis", price_from=since)
    coordinator = entry.runtime_data
    # Gedächtnis auf die ersten 10 Stunden kürzen, dann "Neustart" simulieren:
    # gleicher Wert, aber last_changed = jetzt, Verlauf gelöscht.
    keys = sorted(coordinator._prices["import"], key=int)
    coordinator._prices["import"] = {k: coordinator._prices["import"][k] for k in keys[:10]}
    old_changed = hass.states.get("input_number.strompreis").last_changed
    hass.states.async_set(
        "input_number.strompreis", "25", {"unit_of_measurement": "ct/kWh"}, force_update=True
    )
    assert hass.states.get("input_number.strompreis").last_changed > old_changed

    async def no_history(self, *args, **kwargs):
        return [], []

    with patch.object(PVAmortisationCoordinator, "_async_state_steps", no_history):
        await coordinator.async_recalculate()
        await hass.async_block_till_done()
    assert _total(hass) == pytest.approx(48 * (0.6 * 0.25 + 0.032), abs=0.01)


async def test_remove_entry_deletes_storage(ha, hass: HomeAssistant, hass_storage) -> None:
    """Beim Entfernen der Integration werden Rechenstand und Preisdatei gelöscht."""
    await _base(hass, 24)
    hass.states.async_set("input_number.strompreis", "25", {"unit_of_measurement": "ct/kWh"})
    await async_wait_recording_done(hass)
    entry = await _entry(hass, price_import_entity="input_number.strompreis")
    keys = (f"{DOMAIN}.{entry.entry_id}", f"{DOMAIN}.{entry.entry_id}.prices")
    await hass.async_block_till_done()
    assert all(k in hass_storage for k in keys)
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert not any(k in hass_storage for k in keys)


async def test_ready_when_nothing_new(ha, hass: HomeAssistant) -> None:
    """Ist schon alles gerechnet, gelten die Sensoren sofort als verfügbar."""
    await _base(hass, 24)
    entry = await _entry(hass)
    coordinator = entry.runtime_data
    coordinator._state["complete"] = False
    await coordinator.async_refresh()
    assert coordinator.ready
