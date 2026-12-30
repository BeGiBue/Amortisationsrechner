"""Tests zu Issue #13: Neu berechnen ohne Verlust, Statistik, Viertelstunden, Datenbank."""

from __future__ import annotations

from datetime import date, timedelta
import json
import sqlite3
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.db_schema import StatisticsShortTerm
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics as StatisticsWriter,
    _import_statistics_with_session,
    statistics_during_period,
)
from homeassistant.components.recorder.util import session_scope
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.pv_amortisation.const import DOMAIN
from custom_components.pv_amortisation.database import Database
from custom_components.pv_amortisation.ledger import EnergyRow
from custom_components.pv_amortisation.savings_statistics import STATISTIC_ID

from .common import async_restart_with_files, async_set_dashboard, saved_prices
from .test_060 import (
    IN, _hints, _hour, _next_hours, _now_hour, _operation_then_new_meter, _recent, _set_options,
)
from .test_070 import _answer, _market, _open
from .test_fix_051 import CT, _since
from .test_integration import LEGACY, _import_mean
from .test_nacharbeit import PER_HOUR, _base, _entry, _import, _total


async def _recalculate(hass, entry) -> None:
    await entry.runtime_data.async_recalculate()
    await hass.async_block_till_done()


def _daily(entry) -> dict[str, float]:
    return dict(entry.runtime_data._state["daily"])


async def _savings(hass, period="day") -> dict[str, float]:
    """Ersparnis je Tag (oder Stunde), wie sie eine Statistik-Karte zeigt."""
    await async_wait_recording_done(hass)
    found = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, dt_util.utc_from_timestamp(0), None,
        {STATISTIC_ID}, period, None, {"change"},
    )
    return {
        (local.date().isoformat() if period == "day" else local.isoformat()): row["change"]
        for row in found.get(STATISTIC_ID, [])
        if (local := dt_util.as_local(dt_util.utc_from_timestamp(row["start"])))
    }


async def _assert_statistics(hass, entry) -> None:
    daily = _daily(entry)
    assert await _savings(hass) == pytest.approx(daily, abs=1e-6)


# ------------------------------------------------------- Neu berechnen (Punkt 1)


async def test_recalculate_keeps_days_of_replaced_meter(
    ha, hass: HomeAssistant, freezer
) -> None:
    entry, _ = await _operation_then_new_meter(hass, freezer, 20, 3)
    before = _daily(entry)
    await _recalculate(hass, entry)
    assert _daily(entry) == pytest.approx(before)
    await _recalculate(hass, entry)
    assert _daily(entry) == pytest.approx(before)


async def test_recalculate_keeps_old_days_and_reads_complete_ones(
    ha, hass: HomeAssistant, freezer
) -> None:
    """Alte Statistik zur Hälfte gelöscht, die übrige berichtigt."""
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))
    start = await _recent(hass, hours=24 * 12)
    entry = await _entry(hass)
    before = _daily(entry)
    get_instance(hass).async_clear_statistics(["sensor.grid_out"])
    half = dt_util.start_of_local_day(start + timedelta(days=6))
    # Zeile vor Mitternacht ist der Startwert, danach nur noch 0,2 statt 0,4 kWh
    _import(hass, "sensor.grid_out", "kWh", "energy",
            dt_util.as_utc(half) - timedelta(hours=1), 24 * 7, 0.2)
    await async_wait_recording_done(hass)
    await _recalculate(hass, entry)
    after = _daily(entry)
    day = half.date()
    old = [d for d in before if d < day.isoformat()]
    assert len(old) >= 5
    assert {d: after[d] for d in old} == pytest.approx({d: before[d] for d in old})
    full = (day + timedelta(days=1)).isoformat()
    assert after[full] == pytest.approx(24 * (0.8 * 0.30 + 0.2 * 0.08), abs=0.001)
    await _assert_statistics(hass, entry)


async def test_recalculate_without_any_statistics(ha, hass: HomeAssistant, freezer) -> None:
    await _recent(hass)
    entry = await _entry(hass)
    before = _daily(entry)
    get_instance(hass).async_clear_statistics(["sensor.pv", "sensor.grid_in", "sensor.grid_out"])
    await async_wait_recording_done(hass)
    await _recalculate(hass, entry)
    assert _daily(entry) == pytest.approx(before)
    assert not entry.runtime_data._reread_all


async def test_failed_write_is_repeated(ha, hass: HomeAssistant) -> None:
    """Platte voll beim ersten Monatsblock: Danach fehlt kein Tag."""
    hours = 40 * 24
    await _base(hass, hours)
    original, calls = Database.write, {"n": 0}

    def flaky(self, **kwargs):
        if kwargs.get("rows"):
            calls["n"] += 1
            if calls["n"] == 1:
                raise sqlite3.OperationalError("disk full")
        return original(self, **kwargs)

    with patch.object(Database, "write", flaky):
        entry = await _entry(hass)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert _total(hass) == pytest.approx(hours * PER_HOUR, abs=0.05)


# ------------------------------------------------ Befunde der Prüfungen von 0.8.0


def _dashboard(hass, *solar, extra=(), grid=LEGACY):
    return async_set_dashboard(
        hass, [*({"type": "solar", "stat_energy_from": s} for s in solar), grid, *extra]
    )


def _noon(freezer) -> None:
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))


@pytest.mark.parametrize("new", [["sensor.pv2"], ["sensor.pv2", "sensor.pv3"]])
@pytest.mark.parametrize("swap", [6, 11, 15])
async def test_meter_swapped_yesterday(ha, hass: HomeAssistant, freezer, swap, new) -> None:
    """Zähler gestern um `swap` Uhr getauscht, Dashboard erst heute umgestellt."""
    _noon(freezer)
    today = dt_util.as_utc(dt_util.start_of_local_day())
    start, change = today - timedelta(days=3), today - timedelta(hours=24 - swap)
    _import(hass, "sensor.grid_in", "kWh", "energy", start, 100, 0.5)
    _import(hass, "sensor.grid_out", "kWh", "energy", start, 100, 0.4)
    _import(hass, "sensor.pv", "kWh", "energy", start, 47 + swap, 1.0)
    for meter in new:
        _import(hass, meter, "kWh", "energy", change, 40, 1.0 / len(new))
    await async_wait_recording_done(hass)
    await _dashboard(hass, "sensor.pv")
    entry = await _entry(hass)
    db, day = entry.runtime_data._db, (today - timedelta(days=1)).timestamp()
    before = db.energy(day, change.timestamp())
    await _dashboard(hass, *new)
    await _next_hours(hass, entry, freezer)
    assert db.energy(day, change.timestamp()) == before
    # Die Stunden nach dem Tausch kommen vom neuen Zähler
    later = db.energy(change.timestamp() + 3600, today.timestamp())
    assert [row.own for row in later] == pytest.approx([0.6] * len(later))


async def test_all_meters_swapped_and_recalculated(ha, hass: HomeAssistant, freezer) -> None:
    """Neuer Wechselrichter vor 6 Tagen: Der Tauschtag bleibt, kein falscher Hinweis."""
    _noon(freezer)
    start = await _recent(hass, hours=24 * 12)
    new = start + timedelta(hours=24 * 6)
    for meter, per_hour in (("pv", 1.0), ("grid_in", 0.5), ("grid_out", 0.4)):
        _import(hass, f"sensor.{meter}2", "kWh", "energy", new, 24 * 6 + 4, per_hour)
    await async_wait_recording_done(hass)
    entry = await _entry(hass)
    before = _daily(entry)
    grid = json.loads(json.dumps(LEGACY).replace("grid_in", "grid_in2").replace(
        "grid_out", "grid_out2"))
    await _dashboard(hass, "sensor.pv2", grid=grid)
    await _next_hours(hass, entry, freezer)
    await _recalculate(hass, entry)
    days = sorted(before)[:9]
    assert {d: _daily(entry)[d] for d in days} == pytest.approx({d: before[d] for d in days})
    assert _hints(hass) == {}


async def test_recalculate_keeps_days_of_loaned_meter(
    ha, hass: HomeAssistant, freezer
) -> None:
    """Zähler fällt vier Tage aus, ein anderer springt ein, danach wieder der erste."""
    _noon(freezer)
    start = await _recent(hass, hours=24 * 14)
    gap = range(24 * 4 + 5, 24 * 8 + 5)
    get_instance(hass).async_clear_statistics(["sensor.pv"])
    _import(hass, "sensor.pv", "kWh", "energy", start, 24 * 14 + 30, 1.0, gap)
    _import(hass, "sensor.leih", "kWh", "energy", start + timedelta(hours=gap[0]), 96, 1.0)
    await async_wait_recording_done(hass)
    now = dt_util.utcnow()
    freezer.move_to(start + timedelta(hours=gap[0], minutes=30))
    await _dashboard(hass, "sensor.pv")
    entry = await _entry(hass)
    await _dashboard(hass, "sensor.leih")
    for _ in range(4):
        await _next_hours(hass, entry, freezer, 24)
    await _dashboard(hass, "sensor.pv")
    while dt_util.utcnow() < now:
        await _next_hours(hass, entry, freezer, 24)
    before = _daily(entry)
    first = dt_util.as_local(start + timedelta(hours=gap[0])).date()
    days = [(first + timedelta(days=i)).isoformat() for i in range(5)]
    assert before[days[2]] == pytest.approx(24 * PER_HOUR, abs=0.001)
    await _recalculate(hass, entry)
    assert {d: _daily(entry)[d] for d in days} == pytest.approx({d: before[d] for d in days})


async def test_one_of_two_meters_swapped_yesterday(ha, hass: HomeAssistant, freezer) -> None:
    """Balkonkraftwerk läuft weiter: Die Stunden nach dem Tausch werden trotzdem ergänzt."""
    _noon(freezer)
    today = dt_util.as_utc(dt_util.start_of_local_day())
    start, change = today - timedelta(days=3), today - timedelta(hours=13)
    for meter, first, hours, per_hour in (
        ("grid_in", start, 100, 0.5), ("grid_out", start, 100, 0.4), ("balkon", start, 100, 0.1),
        ("pv", start, 58, 1.0), ("pv2", change, 40, 1.0),
    ):
        _import(hass, f"sensor.{meter}", "kWh", "energy", first, hours, per_hour)
    await async_wait_recording_done(hass)
    await _dashboard(hass, "sensor.pv", "sensor.balkon")
    entry = await _entry(hass)
    await _dashboard(hass, "sensor.pv2", "sensor.balkon")
    await _next_hours(hass, entry, freezer)
    rows = entry.runtime_data._db.energy(
        (today - timedelta(days=1)).timestamp(), today.timestamp()
    )
    assert [r.own for r in rows if r.ts != change.timestamp()] == pytest.approx([0.7] * 23)


async def test_swap_and_added_meter_at_once(ha, hass: HomeAssistant, freezer) -> None:
    """Neuer Wechselrichter und Balkonkraftwerk am selben Tag eingetragen."""
    _noon(freezer)
    today = dt_util.as_utc(dt_util.start_of_local_day())
    start, change = today - timedelta(days=3), today - timedelta(hours=13)
    for meter, first, hours, per_hour in (
        ("grid_in", start, 100, 0.5), ("grid_out", start, 100, 0.4), ("balkon", start, 100, 0.1),
        ("pv", start, 58, 1.0), ("pv2", change, 40, 1.0),
    ):
        _import(hass, f"sensor.{meter}", "kWh", "energy", first, hours, per_hour)
    await async_wait_recording_done(hass)
    await _dashboard(hass, "sensor.pv")
    entry = await _entry(hass)
    db = entry.runtime_data._db
    before = db.energy(0, change.timestamp())
    await _dashboard(hass, "sensor.pv2", "sensor.balkon")
    await _next_hours(hass, entry, freezer)
    assert db.energy(0, change.timestamp()) == before
    later = db.energy(change.timestamp() + 3600, today.timestamp())
    assert [r.own for r in later] == pytest.approx([0.7] * len(later))


async def test_corrected_meter_applies_to_all_days(ha, hass: HomeAssistant, freezer) -> None:
    """Falscher PV-Sensor eingetragen und berichtigt: „Neu berechnen“ gilt für alle Tage."""
    _noon(freezer)
    start = await _recent(hass, hours=24 * 8)
    _import(hass, "sensor.falsch", "kWh", "energy", start, 24 * 8 - 1, 2.0)
    await async_wait_recording_done(hass)
    await _dashboard(hass, "sensor.falsch")
    entry = await _entry(hass)
    await _dashboard(hass, "sensor.pv")
    await _recalculate(hass, entry)
    assert _total(hass) == pytest.approx((24 * 8 - 1) * PER_HOUR, abs=0.01)


async def test_no_house_hint_for_new_system(ha, hass: HomeAssistant, freezer) -> None:
    """Der Netzzähler ist älter, PV und Hausverbrauch beginnen gemeinsam."""
    _noon(freezer)
    start = await _recent(hass, hours=24 * 8)
    get_instance(hass).async_clear_statistics(["sensor.pv"])
    for meter, per_hour in (("pv", 1.0), ("house", 1.1)):
        _import(hass, f"sensor.{meter}", "kWh", "energy", start + timedelta(days=2), 143, per_hour)
    await async_wait_recording_done(hass)
    await _dashboard(
        hass, "sensor.pv", extra=[{"type": "home", "stat_energy_to": "sensor.house"}]
    )
    entry = await _entry(hass)
    assert _hints(hass) == {}
    before = _daily(entry)
    await _recalculate(hass, entry)
    assert _hints(hass) == {}
    assert _daily(entry) == pytest.approx(before)


async def test_added_meter_without_values_at_night(ha, hass: HomeAssistant, freezer) -> None:
    _noon(freezer)
    start = await _recent(hass, hours=24 * 12)
    night = [
        i for i in range(1, 24 * 12 - 1)
        if dt_util.as_local(start + timedelta(hours=i)).hour in (22, 23, 0, 1, 2, 3, 4)
    ]
    _import(hass, "sensor.balkon", "kWh", "energy", start, 24 * 12 - 1, 0.1, night)
    await async_wait_recording_done(hass)
    entry = await _entry(hass)
    before = _daily(entry)
    await _dashboard(hass, "sensor.pv", "sensor.balkon")
    await _recalculate(hass, entry)
    for day in sorted(before)[1:-1]:
        assert _daily(entry)[day] - before[day] == pytest.approx(24 * 0.1 * 0.3, abs=0.001)


async def test_recalculate_uses_older_house_statistics(
    ha, hass: HomeAssistant, freezer
) -> None:
    _noon(freezer)
    start = await _recent(hass, hours=24 * 12)
    _import(hass, "sensor.house", "kWh", "energy", start + timedelta(days=8), 24 * 4 - 1, 1.4)
    await async_wait_recording_done(hass)
    await _dashboard(
        hass, "sensor.pv", extra=[{"type": "home", "stat_energy_to": "sensor.house"}]
    )
    entry = await _entry(hass)
    before = _daily(entry)
    get_instance(hass).async_clear_statistics(["sensor.house"])
    _import(hass, "sensor.house", "kWh", "energy", start, 24 * 12 - 1, 1.4)
    await async_wait_recording_done(hass)
    await _recalculate(hass, entry)
    day = sorted(before)[2]
    assert _daily(entry)[day] - before[day] == pytest.approx(24 * 0.3 * 0.3, abs=0.001)


async def test_lost_database_keeps_daily_values(
    ha, hass: HomeAssistant, freezer, hass_storage
) -> None:
    """Alte Datei von 0.7, danach Zählertausch, dann Datenbank beschädigt."""
    _noon(freezer)
    start = dt_util.as_utc(dt_util.start_of_local_day()) - timedelta(days=20)
    _import(hass, "sensor.grid_in", "kWh", "energy", start, 520, 0.5)
    _import(hass, "sensor.grid_out", "kWh", "energy", start, 520, 0.4)
    _import(hass, "sensor.pv", "kWh", "energy", start, 24 * 18, 1.0)
    _import(hass, "sensor.pv2", "kWh", "energy", start + timedelta(days=18), 90, 1.0)
    await async_wait_recording_done(hass)
    await _dashboard(hass, "sensor.pv")
    entry = await _entry(hass)
    db, key = entry.runtime_data._db, f"{DOMAIN}.{entry.entry_id}.energy"
    old = db.energy(0, (start + timedelta(days=5)).timestamp())
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key, "data": {
        "hours": {str(r.ts): [r.own, r.export, r.house] for r in old}, "complete": True,
    }}
    await _dashboard(hass, "sensor.pv2")
    await _next_hours(hass, entry, freezer)
    before = _daily(entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    db.path.write_bytes(b"kaputt" * 1000)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _daily(entry) == pytest.approx(before, abs=0.3)
    await _assert_statistics(hass, entry)
    # Tage mit vollständigen Energiewerten folgen weiter einem berichtigten Preis
    day = sorted(before)[2]
    await _set_options(hass, entry, price_corrections=[
        {"kind": "import", "start": day, "end": day, "price": 10}
    ])
    assert _daily(entry)[day] == pytest.approx(24 * _hour(10), abs=0.001)


async def test_return_from_older_version(
    ha, hass: HomeAssistant, freezer, hass_storage
) -> None:
    """0.7 hat weitergerechnet und einen neuen Preis bekommen, danach wieder 0.8."""
    _noon(freezer)
    await _recent(hass, hours=48)
    entry = await _entry(hass)
    coordinator = entry.runtime_data
    until, first = int(coordinator._ledger.until), int(coordinator._first_ts)
    state = coordinator._state
    changed, end = until + 24 * 3600, until + 72 * 3600
    assert await hass.config_entries.async_unload(entry.entry_id)
    key = f"{DOMAIN}.{entry.entry_id}"

    def file(suffix, data):
        hass_storage[key + suffix] = {
            "version": 1, "minor_version": 1, "key": key + suffix, "data": data
        }

    file(".energy", {"hours": {str(ts): [0.6, 0.4, 0] for ts in range(first, end, 3600)},
                     "complete": True})
    file(".prices", {"import": {}, "export": {}, "fixed": {
        "import": [[0, 0.3], [changed, 0.6]], "export": [[0, 0.08]]}})
    file("", {**state, "valued_until": end, "signature": "0.7"})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "price_import": 60})
    freezer.tick(72 * 3600)
    before = sum(state["daily"].values())
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert sum(_daily(entry).values()) == pytest.approx(
        before + 24 * _hour(30) + 48 * _hour(60), abs=0.02
    )
    await _assert_statistics(hass, entry)


async def test_half_hour_time_zone(ha, hass: HomeAssistant, freezer) -> None:
    await hass.config.async_set_time_zone("Asia/Kolkata")
    await _quarters(hass, freezer)
    hass.states.async_set("sensor.x", "30", CT)
    entry = await _entry(hass, price_import_entity="sensor.x", price_from=_since())
    before = _daily(entry)
    await _assert_statistics(hass, entry)
    await entry.runtime_data._async_value_hours(date.fromisoformat(max(before)))
    assert _daily(entry) == pytest.approx(before)


async def test_full_disk_at_setup_is_retried(ha, hass: HomeAssistant) -> None:
    await _base(hass, 24)
    entry = await _entry(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_update_entry(entry, options={**entry.options, "price_import": 44})
    with patch.object(Database, "write", side_effect=sqlite3.OperationalError("disk full")):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.SETUP_RETRY


# ------------------------------------------------------------ Statistik (Punkt 2)


async def test_statistics_match_daily_values(ha, hass: HomeAssistant, freezer) -> None:
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))
    start = _now_hour() - timedelta(hours=60)
    for sid, per_hour in (("pv", 1.0), ("grid_in", 0.5), ("grid_out", 0.4)):
        _import(hass, f"sensor.{sid}", "kWh", "energy", start, 100, per_hour)
    await async_wait_recording_done(hass)
    await async_set_dashboard(hass, [{"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY])
    entry = await _entry(hass, start_savings=50)
    await _assert_statistics(hass, entry)
    hours = await _savings(hass, "hour")
    assert len(hours) == 60
    assert list(hours.values()) == pytest.approx([0] + [PER_HOUR] * 59, abs=1e-6)
    # Laufender Betrieb, neuer Preis, Gebühr, eingetragener Preis
    await _next_hours(hass, entry, freezer, 3)
    await _assert_statistics(hass, entry)
    fee = {"type": "export_fee", "value": 30, "start": "2020-01-01"}
    await _set_options(hass, entry, price_components=[fee])
    await _assert_statistics(hass, entry)
    day = sorted(_daily(entry))[1]
    await _set_options(hass, entry, price_corrections=[
        {"kind": "import", "start": day, "end": day, "price": 10}
    ])
    await _assert_statistics(hass, entry)
    # Spätere Inbetriebnahme: frühere Tage verschwinden
    await _set_options(hass, entry, commissioning_date=day)
    assert min(await _savings(hass)) == day
    await _assert_statistics(hass, entry)
    await _set_options(hass, entry, commissioning_date=None)
    await _assert_statistics(hass, entry)


async def test_lost_statistics_are_written_again(ha, hass: HomeAssistant, freezer) -> None:
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))
    start = _now_hour() - timedelta(hours=60)
    for sid, per_hour in (("pv", 1.0), ("grid_in", 0.5), ("grid_out", 0.4)):
        _import(hass, f"sensor.{sid}", "kWh", "energy", start, 100, per_hour)
    await async_wait_recording_done(hass)
    await async_set_dashboard(hass, [{"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY])
    entry = await _entry(hass)
    get_instance(hass).async_clear_statistics([STATISTIC_ID])
    await async_wait_recording_done(hass)
    await _next_hours(hass, entry, freezer)
    await _assert_statistics(hass, entry)


async def test_interrupted_statistics_are_completed(ha, hass: HomeAssistant) -> None:
    """Einstellung geändert, während die Statistik geschrieben wird, danach zurückgestellt."""
    await _base(hass, 96)
    entry = await _entry(hass)
    module = "custom_components.pv_amortisation.savings_statistics"
    coordinator = entry.runtime_data
    fee = {"type": "export_fee", "value": 30, "start": "2020-01-01"}
    original = StatisticsWriter

    def closing(*args):
        coordinator_now = entry.runtime_data
        original(*args)
        coordinator_now._closed = True  # nach dem ersten Paket entladen

    with patch(f"{module}.ROWS_PER_JOB", 10), patch(
        f"{module}.async_add_external_statistics", closing
    ):
        await _set_options(hass, entry, price_components=[fee])
    assert entry.runtime_data is not coordinator
    await _set_options(hass, entry, price_components=[])
    await _assert_statistics(hass, entry)
    assert _total(hass) == pytest.approx(96 * PER_HOUR, abs=0.01)


async def test_statistics_removed_with_integration(ha, hass: HomeAssistant) -> None:
    await _base(hass, 24)
    entry = await _entry(hass)
    assert await _savings(hass)
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert not await _savings(hass)


# ------------------------------------------------------- Viertelstunden (Punkt 3)


async def _import_5min(hass, stat_id, start, values, field="sum") -> None:
    """5-Minuten-Werte in die Kurzzeitstatistik schreiben."""
    mean = field == "mean"
    metadata = get_instance(hass).statistics_meta_manager

    def write() -> None:
        with session_scope(hass=hass) as session:
            meta = metadata.get_many(session, statistic_ids={stat_id})[stat_id][1]
            _import_statistics_with_session(
                get_instance(hass), session, meta,
                [
                    {"start": start + timedelta(minutes=5 * i),
                     **({"mean": v, "min": v, "max": v} if mean else {"sum": v, "state": v})}
                    for i, v in enumerate(values)
                ],
                StatisticsShortTerm,
            )

    await get_instance(hass).async_add_executor_job(write)


async def _quarters(hass, freezer, fine_grid=True):
    """24 Stunden, PV nur im ersten Viertel jeder Stunde, dazu 5-Minuten-Werte."""
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))
    start = await _recent(hass, hours=25)
    first = start - timedelta(minutes=5)

    def running(per_hour, share):
        """Laufende Summe nach jeweils 5 Minuten; `share`: Anteil je Viertelstunde."""
        total, sums = -per_hour, [-per_hour]
        for i in range(25 * 12):
            total += per_hour * share[i % 12 // 3] / 3
            sums.append(total)
        return sums

    await _import_5min(hass, "sensor.pv", first, running(1.0, (1, 0, 0, 0)))
    await _import_5min(hass, "sensor.grid_out", first, running(0.4, (1, 0, 0, 0)))
    if fine_grid:
        await _import_5min(hass, "sensor.grid_in", first, running(0.5, (0.25,) * 4))
    return start


async def test_quarter_hour_prices(ha, hass: HomeAssistant, freezer) -> None:
    """Preis 10 ct im ersten Viertel, sonst 50 ct: Es zählt der Preis bei Sonne."""
    start = await _quarters(hass, freezer)
    _import_mean(hass, "sensor.boerse", "ct/kWh", 40.0, start)
    await async_wait_recording_done(hass)
    await _import_5min(hass, "sensor.boerse", start,
                       ([10.0] * 3 + [50.0] * 9) * 25, "mean")
    entry = await _entry(hass, price_import_entity="sensor.boerse", price_from=_since())
    assert _total(hass) == pytest.approx(24 * _hour(10), abs=0.03)
    db = entry.runtime_data._db
    assert {row.seconds for row in db.energy(start.timestamp() + 3600, 1e11)} == {900}
    assert set(saved_prices(entry, "sensor.boerse").values()) >= {0.1, 0.5}
    await _assert_statistics(hass, entry)
    counts = entry.runtime_data.diagnostics["preisquellen_stunden"]
    assert counts["import_sensor"] == 25
    # Nach dem Löschen der 5-Minuten-Werte durch HA bleiben die Viertelstunden
    total = _total(hass)
    await get_instance(hass).async_add_executor_job(_clear_short_term, hass)
    await _recalculate(hass, entry)
    assert _total(hass) == pytest.approx(total)
    assert {row.seconds for row in db.energy(start.timestamp() + 3600, 1e11)} == {900}


def _clear_short_term(hass) -> None:
    with session_scope(hass=hass) as session:
        session.query(StatisticsShortTerm).delete()


async def test_incomplete_quarters_use_hour(ha, hass: HomeAssistant, freezer) -> None:
    """Fehlt ein Zähler in den 5-Minuten-Werten, gilt das Stundenmittel."""
    start = await _quarters(hass, freezer, fine_grid=False)
    _import_mean(hass, "sensor.boerse", "ct/kWh", 40.0, start)
    await async_wait_recording_done(hass)
    entry = await _entry(hass, price_import_entity="sensor.boerse", price_from=_since())
    assert _total(hass) == pytest.approx(24 * _hour(40), abs=0.03)
    rows = entry.runtime_data._db.energy(0, 1e11)
    assert {row.seconds for row in rows} == {3600}


async def test_fixed_price_keeps_hours(ha, hass: HomeAssistant, freezer) -> None:
    await _quarters(hass, freezer)
    entry = await _entry(hass)
    assert {row.seconds for row in entry.runtime_data._db.energy(0, 1e11)} == {3600}


async def test_changed_input_number_applies_from_quarter(
    ha, hass: HomeAssistant, freezer
) -> None:
    start = await _quarters(hass, freezer)
    now = dt_util.utcnow()
    freezer.move_to(start - timedelta(hours=1))
    hass.states.async_set(IN, "20", CT)
    await async_wait_recording_done(hass)
    # Im zweiten Viertel der zehnten Stunde auf 50 ct
    freezer.move_to(start + timedelta(hours=10, minutes=20))
    hass.states.async_set(IN, "50", CT)
    freezer.move_to(now)
    await async_wait_recording_done(hass)
    entry = await _entry(hass, price_import_entity=IN, price_from=_since())
    saved = saved_prices(entry, IN)
    hour = int(start.timestamp()) + 10 * 3600
    assert [saved[hour + 900 * i] for i in range(4)] == [0.2, 0.5, 0.5, 0.5]


# ------------------------------------------------------------ Datenbank (Punkt 4)


async def test_update_from_070_and_back(ha, hass: HomeAssistant, hass_storage) -> None:
    """Stundenwerte und Preise aus den Dateien von 0.7, die Dateien bleiben liegen."""
    start = await _base(hass, 48)
    entry = await _entry(hass, price_import_entity="input_number.weg", price_from=_since())
    first = int(start.timestamp())
    keys = [first - 3600 * i for i in range(200, 0, -1)] + [first + 3600 * i for i in range(49)]
    energy = {"hours": {str(k): [0.6, 0.4, 0] for k in keys}, "until": keys[-1] + 3600,
              "complete": True, "day_rows": {}, "meters": {}, "last_meters": {},
              "legacy_daily": {}}
    prices = {"import": {str(k): 0.2 for k in keys}, "export": {}, "other": {},
              "fixed": {"import": [[0, 0.3]], "export": [[0, 0.08]]},
              "entities": {"import": [[0, "input_number.weg"]], "export": []},
              "units": {}, "price_from": _since()}
    await async_restart_with_files(hass, entry, energy, prices)
    assert _total(hass) == pytest.approx(249 * _hour(20), abs=0.02)
    assert len(entry.runtime_data._db.energy(0, 1e11)) == 249
    key = f"{DOMAIN}.{entry.entry_id}"
    assert hass_storage[f"{key}.energy"]["data"] == energy
    assert hass_storage[f"{key}.prices"]["data"] == prices
    await _assert_statistics(hass, entry)
    # Beim nächsten Start zählt nur noch die Datenbank
    hass_storage[f"{key}.energy"]["data"] = {"hours": {}}
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _total(hass) == pytest.approx(249 * _hour(20), abs=0.02)


async def test_damaged_database_is_rebuilt(
    ha, hass: HomeAssistant, database_folder, caplog
) -> None:
    await _base(hass, 48)
    entry = await _entry(hass)
    path = entry.runtime_data._db.path
    assert await hass.config_entries.async_unload(entry.entry_id)
    path.write_bytes(b"kaputt" * 1000)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _total(hass) == pytest.approx(48 * PER_HOUR, abs=0.01)
    assert path.with_suffix(".damaged").exists()
    assert "beschädigt" in caplog.text
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert not list(database_folder.iterdir())


async def test_locked_database_retries_setup(ha, hass: HomeAssistant) -> None:
    await _base(hass, 24)
    with patch.object(Database, "open", side_effect=sqlite3.OperationalError("disk full")):
        entry = MockConfigEntry(domain=DOMAIN, title="PV", data={}, version=2, minor_version=2,
                                options={"investment": 1000, "price_import": 30,
                                         "price_export": 8})
        entry.add_to_hass(hass)
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.SETUP_RETRY


def test_write_is_all_or_nothing(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    assert db.open()
    db.write(rows=[EnergyRow(3600, 3600, 1.0, 2.0, 0)], meta={"a": 1})
    with pytest.raises(sqlite3.Error):
        db.write(delete=[3600], prices={"sensor.a": {3600: None}}, meta={"a": 2})
    assert db.energy(0, 1e11) == [EnergyRow(3600, 3600, 1.0, 2.0, 0)]
    assert db.meta("a") == 1
    db.close()


# --------------------------------------------- Einstellungen (Punkte 5 und 6)


async def test_separate_start_dates(ha, hass: HomeAssistant) -> None:
    start = await _base(hass, 72)
    _import_mean(hass, "sensor.bezug", "ct/kWh", 20.0, start)
    _import_mean(hass, "sensor.einspeisung", "ct/kWh", 4.0, start)
    await async_wait_recording_done(hass)
    days = [
        (dt_util.as_local(start).date() + timedelta(days=i)).isoformat() for i in range(4)
    ]
    entry = await _entry(hass, price_import_entity="sensor.bezug", price_from=days[1],
                         price_export_entity="sensor.einspeisung", price_export_from=days[2])
    daily = _daily(entry)
    assert daily[days[1]] == pytest.approx(24 * (0.6 * 0.2 + 0.4 * 0.08), abs=0.001)
    assert daily[days[2]] == pytest.approx(24 * (0.6 * 0.2 + 0.4 * 0.04), abs=0.001)
    # Nur das Datum der Vergütung ändern
    await _set_options(hass, entry, price_export_from=days[1])
    daily = _daily(entry)
    assert daily[days[1]] == pytest.approx(24 * (0.6 * 0.2 + 0.4 * 0.04), abs=0.001)


async def test_common_start_date_is_copied(ha, hass: HomeAssistant) -> None:
    await _base(hass, 24)
    entry = await _entry(hass, price_from="2026-12-01")  # Version 2.1 wie bis 0.7
    assert (entry.version, entry.minor_version) == (2, 2)
    assert entry.options["price_export_from"] == "2026-12-01"


async def test_price_type_of_former_entity(ha, hass: HomeAssistant, freezer) -> None:
    vat = {"type": "import_vat", "value": 100, "start": "2020-01-01"}
    entry = await _market(hass, freezer, price_components=[vat])
    before = _daily(entry)
    hass.states.async_set("sensor.neu", "30", CT)
    await _set_options(hass, entry, price_import_entity="sensor.neu")
    result = await _open(hass, entry, "price_type")
    result = await _answer(hass, result, **{"import": ["sensor.bezug"]})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done(wait_background_tasks=True)
    day = sorted(before)[1]
    # 0,6 kWh je Stunde zu 10 statt 20 ct
    assert before[day] - _daily(entry)[day] == pytest.approx(24 * 0.6 * 0.10, abs=0.001)
    # Auswahl wieder leeren
    result = await _open(hass, entry, "price_type")
    await _answer(hass, result)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _daily(entry)[day] == pytest.approx(before[day])
