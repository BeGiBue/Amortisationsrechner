"""Tests zu Issue #6: alte Preise behalten, Preise eintragen, Zählerlücken, Prognose."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder import get_instance
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.pv_amortisation import calc
from custom_components.pv_amortisation.const import DOMAIN

from .common import async_set_dashboard
from .test_fix_051 import CT, EUR, _since
from .test_integration import LEGACY, _import_mean, _value
from .test_nacharbeit import PER_HOUR, _base, _entry, _import, _total

IN = "input_number.strompreis"


def _hour(value_ct: float) -> float:
    """Ersparnis einer Stunde bei diesem Strompreis."""
    return 0.6 * value_ct / 100 + 0.032


def _now_hour():
    return dt_util.utcnow().replace(minute=0, second=0, microsecond=0)


def _hints(hass) -> dict[str, dict]:
    return {
        i.translation_key: i.translation_placeholders
        for (d, _), i in ir.async_get(hass).issues.items() if d == DOMAIN
    }


async def _set_options(hass, entry, **options) -> None:
    hass.config_entries.async_update_entry(entry, options={**entry.options, **options})
    await hass.async_block_till_done(wait_background_tasks=True)


# ------------------------------------------------------------- Alte Preise


async def test_new_fixed_price_keeps_old_hours(ha, hass: HomeAssistant) -> None:
    await _base(hass, 48)
    entry = await _entry(hass)
    await _set_options(hass, entry, price_import=40, price_export=5)
    assert _total(hass) == pytest.approx(48 * PER_HOUR, abs=0.01)
    await entry.runtime_data.async_recalculate()
    await hass.async_block_till_done()
    assert _total(hass) == pytest.approx(48 * PER_HOUR, abs=0.01)
    # Nach einem Neustart steht der neue Preis noch in der Preisdatei
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    steps = entry.runtime_data._fixed_steps["import"]
    assert [price for _, price in steps] == [0.3, 0.4]
    assert steps[1][0] == pytest.approx(dt_util.utcnow().timestamp(), abs=7200)


async def test_new_fixed_price_applies_to_new_hours(ha, hass: HomeAssistant, freezer) -> None:
    now = _now_hour() + timedelta(minutes=30)
    start = now.replace(minute=0) - timedelta(hours=48)
    freezer.move_to(now)
    for sid, per_hour in (("pv", 1.0), ("grid_in", 0.5), ("grid_out", 0.4)):
        _import(hass, f"sensor.{sid}", "kWh", "energy", start, 58, per_hour)
    await async_wait_recording_done(hass)
    await async_set_dashboard(hass, [{"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY])
    entry = await _entry(hass)
    before = _total(hass)
    await _set_options(hass, entry, price_import=40)
    freezer.move_to(now + timedelta(hours=10))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _total(hass) == pytest.approx(before + 10 * _hour(40), abs=0.01)


async def test_switched_entity_keeps_old_prices(ha, hass: HomeAssistant) -> None:
    """Auch wenn die alte Entität samt Statistik danach gelöscht wird."""
    start = await _base(hass, 48)
    _import_mean(hass, "sensor.alt", "ct/kWh", 20.0, start)
    hass.states.async_set(IN, "50", CT)
    await async_wait_recording_done(hass)
    entry = await _entry(hass, price_import_entity="sensor.alt", price_from=_since())
    assert _total(hass) == pytest.approx(48 * _hour(20), abs=0.01)

    await _set_options(hass, entry, price_import_entity=IN)
    get_instance(hass).async_clear_statistics(["sensor.alt"])
    await async_wait_recording_done(hass)
    await entry.runtime_data.async_recalculate()
    await hass.async_block_till_done()
    assert _total(hass) == pytest.approx(48 * _hour(20), abs=0.01)


@pytest.mark.parametrize("with_date", [True, False])
async def test_first_entity(ha, hass: HomeAssistant, with_date) -> None:
    """Mit Datum gilt die erste Entität ab dem Datum, ohne Datum ab der Auswahl."""
    start = await _base(hass, 48)
    _import_mean(hass, "sensor.neu", "ct/kWh", 20.0, start)
    await async_wait_recording_done(hass)
    entry = await _entry(hass)
    options = {"price_from": _since()} if with_date else {}
    await _set_options(hass, entry, price_import_entity="sensor.neu", **options)
    expected = 48 * (_hour(20) if with_date else PER_HOUR)
    assert _total(hass) == pytest.approx(expected, abs=0.01)


def test_entity_steps() -> None:
    update = calc.update_entity_steps
    assert update([], "a", 100, None, False) == ([[0, "a"]], 100)
    assert update([[0, None]], "a", 100, None, False) == ([[0, None], [100, "a"]], 100)
    assert update([[0, None]], "a", 100, 50, False) == ([[0, "a"]], 0)
    # Datum nachgetragen: gilt für die einzige Entität ab diesem Datum
    assert update([[0, None], [100, "a"]], "a", 200, 50, True) == ([[0, "a"]], 0)
    # Wechsel ohne neues Datum: ab jetzt
    assert update([[0, "a"]], "b", 100, 50, False) == ([[0, "a"], [100, "b"]], 100)
    # Wechsel zusammen mit neuem Datum: ab dem Datum
    assert update([[0, "a"]], "b", 100, 50, True) == ([[0, "a"], [50, "b"]], 50)
    assert update([[0, "a"]], None, 100, 50, False) == ([[0, "a"], [100, None]], 100)
    # Versehen in derselben Stunde rückgängig gemacht
    assert update([[0, "a"], [100, "b"]], "a", 100, None, False) == ([[0, "a"]], 100)


async def test_price_file_from_051(ha, hass: HomeAssistant) -> None:
    """Gemerkte Preise aus 0.5.1 bleiben nach dem Update gültig."""
    start = await _base(hass, 48)
    entry = await _entry(hass, price_import_entity="input_number.weg", price_from=_since())
    memory = {str(int((start + timedelta(hours=i)).timestamp())): 0.2 for i in range(49)}
    await entry.runtime_data._price_store.async_save({"import": memory, "export": {}})
    old = {k: v for k, v in entry.runtime_data._state.items()
           if k not in ("day_counts", "high_prices", "meters_seen", "firsts", "meters")}
    await entry.runtime_data._store.async_save({**old, "signature": "0.5.1"})
    entry.runtime_data._price_save_pending = entry.runtime_data._prices_dirty = False
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _total(hass) == pytest.approx(48 * _hour(20), abs=0.01)


# --------------------------------------------------- Preis für einen Zeitraum


async def _menu(hass, entry, choice):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "menu"
    assert choice in result["menu_options"]
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": choice}
    )


async def test_corrected_price_via_dialog(ha, hass: HomeAssistant) -> None:
    start = await _base(hass, 48)
    entry = await _entry(hass, feed_in_from="2099-01-01")
    base = 48 * 0.6 * 0.30
    assert _total(hass) == pytest.approx(base, abs=0.01)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["menu_options"] == ["settings", "add_correction"]

    first = dt_util.as_local(start).date().isoformat()
    last = (dt_util.as_local(start).date() + timedelta(days=5)).isoformat()
    result = await _menu(hass, entry, "add_correction")
    values = {"kind": "import", "start": last, "end": first, "price": 20}
    result = await hass.config_entries.options.async_configure(result["flow_id"], values)
    assert result["errors"] == {"end": "end_before_start"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**values, "start": first, "end": last}
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _total(hass) == pytest.approx(48 * 0.6 * 0.20, abs=0.01)

    # Vergütung: hat Vorrang vor "Einspeisevergütung ab"
    result = await _menu(hass, entry, "add_correction")
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"kind": "export", "start": first, "end": last, "price": 8}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _total(hass) == pytest.approx(48 * _hour(20), abs=0.01)

    # Einstellungen speichern lässt die eingetragenen Preise stehen
    result = await _menu(hass, entry, "settings")
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"investment": 5000, "start_savings": 0, "price_import": 30, "price_export": 8,
         "feed_in_from": "2099-01-01"},
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(entry.options["price_corrections"]) == 2
    assert _total(hass) == pytest.approx(48 * _hour(20), abs=0.01)

    result = await _menu(hass, entry, "remove_correction")
    await hass.config_entries.options.async_configure(result["flow_id"], {"remove": ["0", "1"]})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _total(hass) == pytest.approx(base, abs=0.01)


def test_corrected_price_days_and_overlap() -> None:
    items = [
        {"kind": "import", "start": "2026-10-01", "end": "2026-10-31", "price": 28},
        {"kind": "import", "start": "2026-10-10", "end": "2026-10-10", "price": 30},
    ]
    assert calc.corrected_price(items, "import", "2026-09-30") is None
    assert calc.corrected_price(items, "import", "2026-10-31") == 0.28
    assert calc.corrected_price(items, "import", "2026-10-10") == 0.30
    assert calc.corrected_price(items, "export", "2026-10-10") is None


async def test_high_price_hint(ha, hass: HomeAssistant, freezer) -> None:
    """28 €/kWh: rechnen, Hinweis zeigen, nach dem Eintragen des Preises verschwindet er."""
    now = dt_util.utcnow()
    start = await _base(hass, 48)
    freezer.move_to(start - timedelta(hours=1))
    hass.states.async_set(IN, "28", EUR)
    freezer.move_to(now)
    await async_wait_recording_done(hass)
    entry = await _entry(hass, price_import_entity=IN, price_from=_since())
    assert _total(hass) == pytest.approx(48 * _hour(2800), abs=0.1)
    assert _hints(hass)["high_price_import"]["price"] == "2800"
    await _set_options(hass, entry, price_corrections=[
        {"kind": "import", "start": _since(), "end": "2099-01-01", "price": 28}
    ])
    assert _total(hass) == pytest.approx(48 * _hour(28), abs=0.01)
    assert "high_price_import" not in _hints(hass)


# ------------------------------------------------------------ Zählerlücken


async def _recent(hass, hours=80, **last):
    """Statistik bis jetzt. `last`: Zähler -> letzte Stunde (von `hours`)."""
    start = _now_hour() - timedelta(hours=hours)
    for sid, per_hour in (("pv", 1.0), ("grid_in", 0.5), ("grid_out", 0.4)):
        _import(hass, f"sensor.{sid}", "kWh", "energy", start, last.get(sid, hours - 1), per_hour)
    await async_wait_recording_done(hass)
    await async_set_dashboard(hass, [{"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY])
    return start


async def test_late_statistics_are_caught_up(ha, hass: HomeAssistant, freezer) -> None:
    """Nachgetragene Statistik der letzten Tage zählt, nichts zählt doppelt."""
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))
    start = await _recent(hass, grid_out=60)
    entry = await _entry(hass)
    coordinator = entry.runtime_data
    before = _total(hass)
    counts = _value(hass, "savings_total").attributes["preisquellen_stunden"]
    _import(hass, "sensor.grid_out", "kWh", "energy", start, 79, 0.4)
    await async_wait_recording_done(hass)
    # Ein Lauf mit neuer Stunde
    coordinator._state["processed_until"] -= 3600
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    hours = counts["self_pv"] - 1  # Zeile 0 ist nur der Nullpunkt
    assert _total(hass) == pytest.approx(hours * PER_HOUR, abs=0.01)
    assert _total(hass) != pytest.approx(before, abs=0.5)
    assert _value(hass, "savings_total").attributes["preisquellen_stunden"] == counts


async def test_repeated_runs_equal_recalculation(ha, hass: HomeAssistant, freezer) -> None:
    """Stündliche Läufe über mehrere Tage ergeben dasselbe wie eine Neuberechnung."""
    now = _now_hour() + timedelta(minutes=30)
    start = now.replace(minute=0) - timedelta(hours=100)
    freezer.move_to(now)
    for sid, per_hour in (("pv", 1.0), ("grid_in", 0.5), ("grid_out", 0.4)):
        _import(hass, f"sensor.{sid}", "kWh", "energy", start, 260, per_hour)
    await async_wait_recording_done(hass)
    await async_set_dashboard(hass, [{"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY])
    entry = await _entry(hass)
    coordinator = entry.runtime_data
    for step in range(7, 155, 7):
        freezer.move_to(now + timedelta(hours=step))
        await coordinator.async_refresh()
    total, counts = coordinator.data.total, coordinator._source_counts()
    daily = dict(coordinator._state["daily"])
    await coordinator.async_recalculate()
    await hass.async_block_till_done()
    assert coordinator.data.total == pytest.approx(total)
    assert coordinator._source_counts() == counts
    assert coordinator._state["daily"] == pytest.approx(daily)
    assert len(coordinator._state["day_counts"]) <= 5


async def test_incomplete_statistics_do_not_remove_days(ha, hass: HomeAssistant) -> None:
    await _recent(hass)
    entry = await _entry(hass)
    coordinator = entry.runtime_data
    before = _total(hass)
    coordinator._state["processed_until"] -= 3600
    original = coordinator._async_fetch_hours

    async def cut(*args):
        hours = await original(*args)
        return {ts: h for ts, h in hours.items() if ts < max(hours) - 5 * 3600}

    with patch.object(coordinator, "_async_fetch_hours", cut):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert _total(hass) == pytest.approx(before)


async def test_replaced_meter_keeps_last_days(ha, hass: HomeAssistant) -> None:
    """Neuer PV-Zähler im Dashboard ohne alte Werte: gerechnete Tage bleiben."""
    start = await _recent(hass)
    entry = await _entry(hass)
    before = _total(hass)
    _import(hass, "sensor.pv2", "kWh", "energy", start + timedelta(hours=78), 1, 1.0)
    await async_wait_recording_done(hass)
    await async_set_dashboard(hass, [{"type": "solar", "stat_energy_from": "sensor.pv2"}, LEGACY])
    coordinator = entry.runtime_data
    coordinator._state["processed_until"] -= 3600
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _total(hass) >= before


async def test_silent_meter_hint(ha, hass: HomeAssistant) -> None:
    start = await _recent(hass, grid_out=50)
    entry = await _entry(hass)
    coordinator = entry.runtime_data
    assert "meter_silent" not in _hints(hass)  # erst nach 24 Stunden im Dashboard
    coordinator._state["meters_seen"] = {
        k: v - 90000 for k, v in coordinator._state["meters_seen"].items()
    }
    await coordinator.async_refresh()
    assert _hints(hass)["meter_silent"]["entity"] == "sensor.grid_out"
    _import(hass, "sensor.grid_out", "kWh", "energy", start, 79, 0.4)
    await async_wait_recording_done(hass)
    await coordinator.async_refresh()
    assert "meter_silent" not in _hints(hass)


def test_silent_meters() -> None:
    day = {float(i) for i in range(1, 41)}
    assert calc.silent_meters({"a": day, "b": {1.0, 16.0}}) == ({"b"}, False)
    assert calc.silent_meters({"a": day, "b": {17.0}}) == (set(), False)
    # HA war aus: alle Zähler enden gleichzeitig
    assert calc.silent_meters({"a": {1.0, 2.0}, "b": {1.0, 2.0}}) == (set(), False)
    assert calc.silent_meters({"a": set(), "b": set()}) == (set(), True)


@pytest.mark.parametrize("house", [False, True])
async def test_grid_meter_starts_later(ha, hass: HomeAssistant, house) -> None:
    """Hinweis bei später gestarteter Einspeisung, beim Bezug nur mit Hausverbrauch."""
    start = _now_hour() - timedelta(hours=80)
    _import(hass, "sensor.pv", "kWh", "energy", start, 79, 1.0)
    _import(hass, "sensor.house", "kWh", "energy", start, 79, 1.1)
    _import(hass, "sensor.grid_in", "kWh", "energy", start + timedelta(hours=30), 49, 0.5)
    _import(hass, "sensor.grid_out", "kWh", "energy", start + timedelta(hours=30), 49, 0.4)
    await async_wait_recording_done(hass)
    sources = [{"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY]
    if house:
        sources.append({"type": "home", "stat_energy_to": "sensor.house"})
    await async_set_dashboard(hass, sources)
    entry = await _entry(hass)
    assert "grid_export_statistics" in _hints(hass)
    assert ("grid_import_statistics" in _hints(hass)) is house
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert not _hints(hass)


# ----------------------------------------------- Einheit, Prognose, Entfernen


async def test_last_known_unit_is_used(ha, hass: HomeAssistant) -> None:
    """Fehlt die Einheit im laufenden Betrieb, gilt die gemerkte."""
    await _base(hass, 48)
    hass.states.async_set(IN, "85", {"unit_of_measurement": "€/MWh"})
    await async_wait_recording_done(hass)
    since = (dt_util.now() - timedelta(days=10)).date().isoformat()
    entry = await _entry(hass, price_import_entity=IN, price_from=since)
    assert entry.runtime_data._units == {IN: "€/MWh"}
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data._units == {IN: "€/MWh"}
    hass.states.async_set(IN, "95", {"friendly_name": "x"})
    await async_wait_recording_done(hass)
    now = dt_util.utcnow().timestamp()
    _, prices = await entry.runtime_data._async_state_steps(IN, now - 5, now + 5, None)
    assert prices[-1] == pytest.approx(0.095)


def test_provisional_forecast() -> None:
    today = date(2026, 12, 23)

    def summary(days, investment=10000):
        daily = {(today - timedelta(days=i)).isoformat(): 1.0 for i in range(days)}
        return calc.summarize(daily, 0, investment, today)

    assert summary(100).provisional
    assert summary(364).provisional
    assert not summary(365).provisional
    assert not summary(100, investment=50).provisional  # schon erreicht


async def test_provisional_attribute(ha, hass: HomeAssistant) -> None:
    await _base(hass, 48)
    await _entry(hass)
    assert _value(hass, "payback_date").attributes["vorlaeufig"] is True


async def test_removed_during_calculation_leaves_no_files(
    ha, hass: HomeAssistant, hass_storage
) -> None:
    await _base(hass, 48)
    entry = await _entry(hass)
    coordinator = entry.runtime_data
    original = coordinator._async_fetch_hours

    async def remove_meanwhile(*args):
        assert await hass.config_entries.async_remove(entry.entry_id)
        return await original(*args)

    with patch.object(coordinator, "_async_fetch_hours", remove_meanwhile):
        await coordinator.async_recalculate()
        await hass.async_block_till_done()
    assert not [k for k in hass_storage if k.startswith(DOMAIN)]


# -------------------------------------------- Testlücken aus dem Review (#4)


async def test_battery_end_to_end(ha, hass: HomeAssistant) -> None:
    start = await _base(hass, 48)
    _import(hass, "sensor.bat_in", "kWh", "energy", start, 48, 0.3)
    _import(hass, "sensor.bat_out", "kWh", "energy", start, 48, 0.2)
    await async_wait_recording_done(hass)
    await async_set_dashboard(hass, [
        {"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY,
        {"type": "battery", "stat_energy_from": "sensor.bat_out",
         "stat_energy_to": "sensor.bat_in"},
    ])
    await _entry(hass)
    assert _total(hass) == pytest.approx(48 * (0.5 * 0.30 + 0.032), abs=0.01)


@pytest.mark.parametrize(
    ("day", "hours"), [("2026-10-25", 25), ("2026-03-29", 23), ("2026-12-31", 24)]
)
async def test_clock_change_and_new_year(ha, hass: HomeAssistant, freezer, day, hours) -> None:
    """Zeitumstellung und Jahreswechsel: jede Stunde zählt zu ihrem Ortstag."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    midnight = dt_util.start_of_local_day(date.fromisoformat(day))
    start = dt_util.as_utc(midnight) - timedelta(hours=25)
    freezer.move_to(start + timedelta(hours=90))
    for sid, per_hour in (("pv", 1.0), ("grid_in", 0.5), ("grid_out", 0.4)):
        _import(hass, f"sensor.{sid}", "kWh", "energy", start, 80, per_hour)
    await async_wait_recording_done(hass)
    await async_set_dashboard(hass, [{"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY])
    entry = await _entry(hass)
    daily = entry.runtime_data._state["daily"]
    assert daily[day] == pytest.approx(hours * PER_HOUR)
    if day == "2026-12-31":
        new_year = sum(v for k, v in daily.items() if k.startswith("2027"))
        assert float(_value(hass, "savings_year").state) == pytest.approx(new_year, abs=0.01)
