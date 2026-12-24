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

from custom_components.pv_amortisation.coordinator import PVAmortisationCoordinator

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
    assert update([], "a", 100, 40, True) == [[0, None], [40, "a"]]
    assert update([], None, 100, 40, True) == [[0, None]]
    a = [[0, None], [40, "a"]]
    # Erste Entität: ab "Eigene Preise gelten ab", ohne Datum ab jetzt
    assert update([[0, None]], "a", 100, 50, False) == [[0, None], [50, "a"]]
    assert update([[0, None]], "a", 100, None, False) == [[0, None], [100, "a"]]
    # Nur das Datum geändert
    assert update(a, "a", 200, 60, True) == [[0, None], [60, "a"]]
    # Wechsel: ab jetzt oder ab dem gleichzeitig geänderten Datum, davor bleibt a
    assert update(a, "b", 100, 40, False) == [*a, [100, "b"]]
    assert update(a, "b", 100, 90, True) == [*a, [90, "b"]]
    assert update(a, "b", 100, 20, True) == [[0, None], [20, "b"]]
    # Datum nachgereicht
    assert update([*a, [100, "b"]], "b", 200, 90, True) == [*a, [90, "b"]]
    assert update(a, None, 100, 40, False) == [*a, [100, None]]
    # Versehen in derselben Stunde rückgängig gemacht
    assert update([*a, [100, "b"]], "a", 100, None, False) == a


async def _two_tariffs(hass, start):
    for sensor, price in (("alt", 20.0), ("neu", 40.0), ("ein", 5.0)):
        _import_mean(hass, f"sensor.{sensor}", "ct/kWh", price, start)
    await async_wait_recording_done(hass)


async def test_new_tariff_from_date_keeps_old_entity(ha, hass: HomeAssistant, freezer) -> None:
    """Neue Entität und neues Datum zusammen: davor gilt die alte, die andere Preisart bleibt."""
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))
    start = await _recent(hass, hours=48)
    await _two_tariffs(hass, start)
    entry = await _entry(hass, price_import_entity="sensor.alt", price_export_entity="sensor.ein",
                         price_from=_since())
    today = dt_util.now().date().isoformat()
    await _set_options(hass, entry, price_import_entity="sensor.neu", price_from=today)
    new = 11  # Stunden 0 bis 11 Uhr, die letzte liegt noch in der Zukunft der Statistik
    counts = entry.runtime_data._state["day_counts"][today]["import_sensor"]
    assert counts in (new, new + 1)
    old = 47 - counts
    expected = old * (0.6 * 0.20) + counts * (0.6 * 0.40) + 47 * 0.4 * 0.05
    assert _total(hass) == pytest.approx(expected, abs=0.01)


async def test_wrong_entity_can_be_undone(ha, hass: HomeAssistant, freezer) -> None:
    """Gemerkte Preise überstehen einen Fehlgriff, auch ohne Verlauf im Recorder."""
    now = dt_util.utcnow()
    start = await _base(hass, 48)
    _import_mean(hass, "sensor.falsch", "ct/kWh", 90.0, start)
    freezer.move_to(start - timedelta(hours=1))
    hass.states.async_set(IN, "20", CT)
    freezer.move_to(now)
    await async_wait_recording_done(hass)
    since = _since()
    entry = await _entry(hass, price_import_entity=IN, price_from=since)
    assert _total(hass) == pytest.approx(48 * _hour(20), abs=0.01)
    hass.states.async_remove(IN)

    async def no_history(self, *args, **kwargs):
        return [], []

    earlier = (dt_util.now() - timedelta(days=12)).date().isoformat()
    with patch.object(PVAmortisationCoordinator, "_async_state_steps", no_history):
        await _set_options(hass, entry, price_import_entity="sensor.falsch", price_from=earlier)
        assert _total(hass) == pytest.approx(48 * _hour(90), abs=0.01)
        # Weg aus der README: Entität, dann Datum um einen Tag ändern und zurück
        await _set_options(hass, entry, price_import_entity=IN)
        assert _total(hass) == pytest.approx(48 * _hour(90), abs=0.01)
        await _set_options(hass, entry, price_from=since)
        await _set_options(hass, entry, price_from=earlier)
        assert _total(hass) == pytest.approx(48 * _hour(20), abs=0.01)
        # Datum leeren ändert nichts
        options = {k: v for k, v in entry.options.items() if k != "price_from"}
        hass.config_entries.async_update_entry(entry, options=options)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert _total(hass) == pytest.approx(48 * _hour(20), abs=0.01)


async def test_open_valuation_survives_restart(ha, hass: HomeAssistant) -> None:
    """"Neu berechnen" liest ein, das Bewerten scheitert, danach Neustart."""
    start = await _recent(hass, grid_out=40)
    entry = await _entry(hass)
    _import(hass, "sensor.grid_out", "kWh", "energy", start, 79, 0.4)
    await async_wait_recording_done(hass)
    with patch.object(entry.runtime_data, "_async_add_prices", side_effect=RuntimeError):
        await entry.runtime_data.async_recalculate()
        await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    total = _total(hass)
    await entry.runtime_data.async_recalculate()
    await hass.async_block_till_done()
    assert _total(hass) == pytest.approx(total)


async def test_new_entity_without_value_uses_fixed_price(
    ha, hass: HomeAssistant, freezer
) -> None:
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))
    start = await _recent(hass, hours=48)
    await _two_tariffs(hass, start)
    entry = await _entry(hass, price_import_entity="sensor.alt", price_from=_since())
    today = dt_util.now().date().isoformat()
    await _set_options(hass, entry, price_import_entity="input_number.leer", price_from=today)
    counts = entry.runtime_data._state["day_counts"][today]
    assert "import_sensor" not in counts
    assert counts["import_fixed"] > 0


async def _downgrade(hass, entry, daily=None, prices=None) -> None:
    """Dateien so hinterlassen, wie 0.5.1 sie schreibt, und neu laden."""
    coordinator = entry.runtime_data
    state = coordinator._state
    coordinator._closed = True
    for store in (coordinator._price_store, coordinator._ledger_store):
        store._closed = True
    await coordinator._ledger_store._store.async_remove()
    await coordinator._price_store._store.async_save(prices or {"import": {}, "export": {}})
    await coordinator._store.async_save({
        "installed_at": state["installed_at"], "signature": "0.5.1", "complete": True,
        "processed_until": dt_util.utcnow().timestamp(), "source_counts": {},
        "daily": daily or state["daily"], "last_import_price": None, "last_export_price": None,
    })
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_update_from_051(ha, hass: HomeAssistant) -> None:
    """Gemerkte Preise und Tage ohne Statistik bleiben nach dem Update."""
    start = await _base(hass, 48)
    entry = await _entry(hass, price_import_entity="input_number.weg", price_from=_since())
    memory = {str(int((start + timedelta(hours=i)).timestamp())): 0.2 for i in range(49)}
    old_day = dt_util.as_local(start - timedelta(days=30)).date().isoformat()
    daily = {d: v * _hour(20) / PER_HOUR for d, v in entry.runtime_data._state["daily"].items()}
    await _downgrade(hass, entry, {**daily, old_day: 5.0},
                     {"import": memory, "export": {}})
    assert _total(hass) == pytest.approx(48 * _hour(20) + 5, abs=0.01)
    await _set_options(hass, entry, price_import=50)
    assert _total(hass) == pytest.approx(48 * _hour(20) + 5, abs=0.01)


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
    assert result["menu_options"] == ["settings", "add_correction", "market_price"]

    first = dt_util.as_local(start).date().isoformat()
    last = (dt_util.as_local(start).date() + timedelta(days=5)).isoformat()
    result = await _menu(hass, entry, "add_correction")
    values = {"kind": "import", "start": last, "end": first, "price": 20}
    result = await hass.config_entries.options.async_configure(result["flow_id"], values)
    assert result["errors"] == {"end": "end_before_start"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**values, "start": first, "end": last, "price": 0}
    )
    assert result["errors"] == {"price": "price_zero"}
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
    freezer.tick(3600)  # ein Lauf mit neuer Stunde
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _total(hass) != pytest.approx(before, abs=0.5)
    total = _total(hass)
    now = _value(hass, "savings_total").attributes["preisquellen_stunden"]
    assert now["self_pv"] - counts["self_pv"] in (0, 1)
    await coordinator.async_recalculate()
    await hass.async_block_till_done()
    assert _total(hass) == pytest.approx(total)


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


async def _next_hours(hass, entry, freezer, hours=1) -> None:
    freezer.tick(hours * 3600)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def test_renamed_sensor_does_not_remove_days(ha, hass: HomeAssistant, freezer) -> None:
    """Dashboard zeigt noch auf den alten Namen, dessen Statistik weg ist."""
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))
    start = _now_hour() - timedelta(hours=80)
    for sid, per_hour in (("pv", 1.0), ("neu", 1.0), ("grid_in", 0.5), ("grid_out", 0.4)):
        _import(hass, f"sensor.{sid}", "kWh", "energy", start, 90, per_hour)
    await async_wait_recording_done(hass)
    await async_set_dashboard(hass, [{"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY])
    entry = await _entry(hass)
    before = _total(hass)
    get_instance(hass).async_clear_statistics(["sensor.pv"])
    await async_wait_recording_done(hass)
    await _next_hours(hass, entry, freezer, 2)
    missing = 2 * (-0.4 * 0.30 + 0.032)  # nur die neuen Stunden sind falsch
    assert _total(hass) == pytest.approx(before + missing, abs=0.01)
    # Dashboard berichtigt: auch die falschen Stunden werden nachgeholt
    await async_set_dashboard(hass, [{"type": "solar", "stat_energy_from": "sensor.neu"}, LEGACY])
    await _next_hours(hass, entry, freezer)
    assert _total(hass) == pytest.approx(before + 3 * PER_HOUR, abs=0.01)


async def test_lost_database_and_replaced_meters_keep_savings(
    ha, hass: HomeAssistant, freezer
) -> None:
    """Datenbank neu, Zähler getauscht, danach Preis eingetragen: nichts geht verloren."""
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))
    await _recent(hass)
    entry = await _entry(hass)
    before = _total(hass)
    get_instance(hass).async_clear_statistics(["sensor.pv", "sensor.grid_in", "sensor.grid_out"])
    await async_wait_recording_done(hass)
    sources = [{"type": "solar", "stat_energy_from": "sensor.pv2"},
               {**LEGACY,
                "flow_from": [{**LEGACY["flow_from"][0], "stat_energy_from": "sensor.in2"}],
                "flow_to": [{**LEGACY["flow_to"][0], "stat_energy_to": "sensor.out2"}]}]
    start = _now_hour()
    for sid, per_hour in (("pv2", 1.0), ("in2", 0.5), ("out2", 0.4)):
        _import(hass, f"sensor.{sid}", "kWh", "energy", start, 30, per_hour)
    await async_wait_recording_done(hass)
    await async_set_dashboard(hass, sources)
    await _next_hours(hass, entry, freezer, 5)
    after = _total(hass)
    assert after == pytest.approx(before + 4 * PER_HOUR, abs=0.25)
    assert not [k for k in _hints(hass) if k.startswith("grid")]
    await _set_options(hass, entry, price_corrections=[
        {"kind": "import", "start": "2020-01-01", "end": "2020-01-02", "price": 10}
    ])
    assert _total(hass) == pytest.approx(after)
    # "Neu berechnen" liest dagegen nur, was die heutigen Zähler haben
    await entry.runtime_data.async_recalculate()
    await hass.async_block_till_done()
    assert _total(hass) < before


async def _operation_then_new_meter(hass, freezer, hours, gap):
    """Stündlicher Betrieb, danach neuer PV-Zähler, der nur neue Stunden kennt."""
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))
    start = _now_hour() - timedelta(hours=48)
    for sid, per_hour in (("pv", 1.0), ("grid_in", 0.5), ("grid_out", 0.4)):
        _import(hass, f"sensor.{sid}", "kWh", "energy", start, 100, per_hour)
    new = start + timedelta(hours=47 + hours)
    _import(hass, "sensor.pv2", "kWh", "energy", new, 53 - hours, 1.0)
    await async_wait_recording_done(hass)
    await async_set_dashboard(hass, [{"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY])
    entry = await _entry(hass)
    for _ in range(hours):
        await _next_hours(hass, entry, freezer)
    before = _total(hass)
    await async_set_dashboard(hass, [{"type": "solar", "stat_energy_from": "sensor.pv2"}, LEGACY])
    await _next_hours(hass, entry, freezer, gap)
    return entry, before


@pytest.mark.parametrize(("hours", "gap"), [(30, 1), (20, 8)])
async def test_replaced_meter_after_days_of_operation(
    ha, hass: HomeAssistant, freezer, hours, gap
) -> None:
    """Der Schutz gilt auch für Tage, die Stunde für Stunde gewachsen sind.

    Auch wenn danach mehrere neue Stunden auf einmal dazukommen.
    """
    entry, before = await _operation_then_new_meter(hass, freezer, hours, gap)
    for _ in range(11):
        await _next_hours(hass, entry, freezer)
    assert _total(hass) == pytest.approx(before + (11 + gap) * PER_HOUR, abs=0.01)


async def test_crash_after_replaced_meter(ha, hass: HomeAssistant, freezer) -> None:
    entry, before = await _operation_then_new_meter(hass, freezer, 20, 1)
    # Absturz: Beim Entladen wird nichts mehr gesichert
    entry.runtime_data._ledger_store._closed = True
    entry.runtime_data._ledger_store._pending = False
    entry.runtime_data._ledger_store._store._async_cleanup_delay_listener()
    entry.runtime_data._ledger_store._store._async_cleanup_final_write_listener()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await _next_hours(hass, entry, freezer)
    assert _total(hass) == pytest.approx(before + 2 * PER_HOUR, abs=0.01)


@pytest.mark.parametrize("age", [2, 30])
async def test_old_days_stay_after_update_with_young_statistics(
    ha, hass: HomeAssistant, freezer, age
) -> None:
    """PV-Zähler kurz vor dem Update getauscht: alte Tage bleiben auch in den Tagen danach."""
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))
    start = _now_hour() - timedelta(hours=age)
    for sid, per_hour in (("pv", 1.0), ("grid_in", 0.5), ("grid_out", 0.4)):
        _import(hass, f"sensor.{sid}", "kWh", "energy", start, 150, per_hour)
    await async_wait_recording_done(hass)
    await async_set_dashboard(hass, [{"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY])
    entry = await _entry(hass)
    first = dt_util.as_local(start).date()
    old = {(first - timedelta(days=i)).isoformat(): 5.0 for i in range(6)}
    today = dt_util.now().date().isoformat()
    await _downgrade(hass, entry, {today: 0.1, **old})
    for _ in range(20):
        await _next_hours(hass, entry, freezer, 5)
    daily = entry.runtime_data._state["daily"]
    assert {d: daily[d] for d in old} == pytest.approx(old)
    total = _total(hass)
    await _set_options(hass, entry, price_corrections=[
        {"kind": "import", "start": "2020-01-01", "end": "2020-01-02", "price": 10}
    ])
    assert _total(hass) == pytest.approx(total)


async def test_recalculate_without_statistics_keeps_values(ha, hass: HomeAssistant) -> None:
    await _recent(hass)
    entry = await _entry(hass)
    before = _total(hass)
    get_instance(hass).async_clear_statistics(["sensor.pv"])
    await async_wait_recording_done(hass)
    await entry.runtime_data.async_recalculate()
    await hass.async_block_till_done()
    assert _total(hass) == pytest.approx(before)
    assert _value(hass, "savings_total").attributes["berechnung_laeuft"] is False


async def test_failed_valuation_is_repeated(ha, hass: HomeAssistant, freezer) -> None:
    now = _now_hour() + timedelta(minutes=30)
    freezer.move_to(now)
    start = now.replace(minute=0) - timedelta(hours=48)
    for sid, per_hour in (("pv", 1.0), ("grid_in", 0.5), ("grid_out", 0.4)):
        _import(hass, f"sensor.{sid}", "kWh", "energy", start, 60, per_hour)
    await async_wait_recording_done(hass)
    await async_set_dashboard(hass, [{"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY])
    entry = await _entry(hass)
    before = _total(hass)
    with patch.object(entry.runtime_data, "_async_add_prices", side_effect=RuntimeError):
        await _next_hours(hass, entry, freezer, 2)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _total(hass) == pytest.approx(before + 2 * PER_HOUR, abs=0.01)


async def test_new_price_is_saved_at_once(
    ha, hass: HomeAssistant, hass_storage, freezer
) -> None:
    """Ein neuer Preis ohne Langzeitstatistik übersteht auch einen Absturz."""
    now = dt_util.utcnow()
    await _recent(hass)
    freezer.move_to(now - timedelta(hours=100))
    hass.states.async_set(IN, "20", CT)
    freezer.move_to(now)
    await async_wait_recording_done(hass)
    entry = await _entry(hass, price_import_entity=IN, price_from=_since())
    key = f"{DOMAIN}.{entry.entry_id}.prices"
    assert set(hass_storage[key]["data"]["import"].values()) == {0.2}


async def test_damaged_energy_file_is_read_again(ha, hass: HomeAssistant) -> None:
    await _base(hass, 48)
    entry = await _entry(hass)
    coordinator = entry.runtime_data
    coordinator._ledger_store._closed = True
    await coordinator._ledger_store._store.async_save({"hours": "kaputt"})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _total(hass) == pytest.approx(48 * PER_HOUR, abs=0.01)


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
