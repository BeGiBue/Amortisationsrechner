"""Tests zu Issue #11: Aufschläge, Mehrwertsteuer, Marktprämie und Gebühren."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import json
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.pv_amortisation import calc, components as pc
from custom_components.pv_amortisation.labels import component_label

from .test_060 import _menu, _next_hours, _recent, _set_options
from .test_fix_051 import _since
from .common import async_set_dashboard
from .test_integration import LEGACY, _import_mean, _value
from .test_nacharbeit import _entry, _import, _total

DAY = "2026-12-23"


def _surcharge(value, **extra):
    return {"type": pc.IMPORT_SURCHARGE, "value": value, "start": "2026-01-01", **extra}


def _at(hour, minute=0, day=DAY):
    return datetime.combine(date.fromisoformat(day), datetime.min.time()).replace(
        hour=hour, minute=minute
    )


# ------------------------------------------------------------- Rechenlogik


def test_import_price_with_vat_and_surcharges() -> None:
    c = pc.PriceComponents([
        {"type": pc.IMPORT_VAT, "value": 19, "start": "2026-01-01"},
        _surcharge(15.5),
        _surcharge(-0.5),
    ])
    assert c.import_price(0.10, _at(12)) == pytest.approx(0.119 + 0.15)
    # Negativer Börsenpreis: Steuer mindert ihn mit, Aufschläge bleiben
    assert c.import_price(-0.10, _at(12)) == pytest.approx(-0.119 + 0.15)
    assert c.import_price(0.10, _at(12, day="2025-12-31")) == pytest.approx(0.10)
    assert pc.PriceComponents([]).import_price(0.10, _at(12)) == 0.10
    assert pc.PriceComponents([]).export_price(-0.02, _at(12)) == -0.02


@pytest.mark.parametrize(
    ("window", "hour", "minute", "share"),
    [
        (("17:00:00", "22:00:00"), 16, 0, 0),
        (("17:00:00", "22:00:00"), 17, 0, 1),
        (("17:00:00", "22:00:00"), 21, 0, 1),
        (("17:00:00", "22:00:00"), 22, 0, 0),
        (("22:00:00", "06:00:00"), 23, 0, 1),
        (("22:00:00", "06:00:00"), 0, 0, 1),
        (("22:00:00", "06:00:00"), 6, 0, 0),
        (("22:00:00", "00:00:00"), 23, 0, 1),
        (("22:00:00", "00:00:00"), 0, 0, 0),
        (("00:00:00", "06:00:00"), 0, 0, 1),
        # Angebrochene Stunde zählt anteilig
        (("17:15:00", "22:00:00"), 17, 0, 0.75),
        (("17:15:00", "17:45:00"), 17, 0, 0.5),
        # Zeitzone mit halber Stunde: Stunde beginnt um :30
        (("00:00:00", "06:00:00"), 23, 30, 0.5),
        (("08:00:00", "08:00:00"), 3, 0, 1),
    ],
)
def test_time_windows(window, hour, minute, share) -> None:
    c = pc.PriceComponents([_surcharge(10, time_from=window[0], time_to=window[1])])
    assert c.import_price(0, _at(hour, minute)) == pytest.approx(share * 0.10)


def test_months_and_end() -> None:
    c = pc.PriceComponents([_surcharge(10, months=["1", "12"], end="2026-12-23")])
    assert c.import_price(0, _at(12)) == pytest.approx(0.10)
    assert c.import_price(0, _at(12, day="2026-12-24")) == 0
    assert c.import_price(0, _at(12, day="2026-11-30")) == 0


def test_export_price_and_steps() -> None:
    c = pc.PriceComponents([
        {"type": pc.EXPORT_DEDUCTION, "value": 0, "start": "2027-01-01"},
        {"type": pc.EXPORT_DEDUCTION, "value": 1, "start": "2026-12-01"},
        {"type": pc.EXPORT_PREMIUM, "value": 3, "month": "2026-12"},
    ])
    assert c.export_price(0.04, _at(12)) == pytest.approx(0.06)
    assert c.export_price(0.04, _at(12, day="2026-11-30")) == pytest.approx(0.04)
    assert c.export_price(0.04, _at(12, day="2027-01-01")) == pytest.approx(0.04)


def test_fees_per_day() -> None:
    c = pc.PriceComponents([
        {"type": pc.EXPORT_FEE, "value": 3.1, "start": "2026-12-30"},
        {"type": pc.EXPORT_FEE, "value": 0, "start": "2027-01-02"},
    ])
    fees = c.fees(date(2026, 12, 1), date(2027, 1, 10))
    assert fees == pytest.approx({"2026-12-30": 0.1, "2026-12-31": 0.1, "2027-01-01": 0.1})
    assert c.fees(date(2026, 12, 31), date(2026, 12, 31)) == pytest.approx({"2026-12-31": 0.1})
    assert pc.PriceComponents([]).fees(date(2026, 1, 1), date(2026, 2, 1)) == {}


def test_same_start_or_month_is_replaced() -> None:
    items: list = []
    for value in (1, 2):
        items = pc.add_component(items, {"type": pc.EXPORT_PREMIUM, "month": "2026-12", "value": value})
        items = pc.add_component(items, {"type": pc.EXPORT_FEE, "start": DAY, "value": value})
        items = pc.add_component(items, _surcharge(value))
    assert [i["value"] for i in items if i["type"] == pc.EXPORT_PREMIUM] == [2]
    assert [i["value"] for i in items if i["type"] == pc.EXPORT_FEE] == [2]
    assert [i["value"] for i in items if i["type"] == pc.IMPORT_SURCHARGE] == [1, 2]


def test_labels() -> None:
    item = _surcharge(8.25, time_from="17:00:00", time_to="22:00:00", months=["12", "1"],
                      end="2026-12-31")
    assert component_label(item, True) == (
        "Aufschlag Bezug 8,25 ct/kWh, 17:00–22:00, Jan/Dez, ab 01.01.2026, bis 31.12.2026"
    )
    premium = {"type": pc.EXPORT_PREMIUM, "value": 10, "month": "2026-12"}
    assert component_label(premium, False) == "Market premium 10 ct/kWh, December 2026"


# ------------------------------------------------- Im simulierten Home Assistant


async def _market(hass, freezer, **options):
    """Börsenpreis 10 ct im Bezug und 4 ct bei der Einspeisung."""
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))
    start = await _recent(hass, hours=48)
    _import_mean(hass, "sensor.bezug", "ct/kWh", 10.0, start)
    _import_mean(hass, "sensor.einspeisung", "€/MWh", 40.0, start)
    await async_wait_recording_done(hass)
    return await _entry(hass, price_import_entity="sensor.bezug", price_from=_since(),
                        price_export_entity="sensor.einspeisung", **options)


async def test_components_in_total(ha, hass: HomeAssistant, freezer) -> None:
    entry = await _market(hass, freezer)
    base = 47 * (0.6 * 0.10 + 0.4 * 0.04)
    assert _total(hass) == pytest.approx(base, abs=0.01)
    since = _since()
    months = {(dt_util.now().date() - timedelta(days=i)).isoformat()[:7] for i in range(3)}
    items = [
        {"type": pc.IMPORT_VAT, "value": 19, "start": since},
        {"type": pc.IMPORT_SURCHARGE, "value": 15, "start": since},
        {"type": pc.EXPORT_DEDUCTION, "value": 1, "start": since},
        *({"type": pc.EXPORT_PREMIUM, "value": 3, "month": m} for m in months),
    ]
    await _set_options(hass, entry, price_components=items)
    priced = 47 * (0.6 * 0.269 + 0.4 * 0.06)
    assert _total(hass) == pytest.approx(priced, abs=0.01)
    price = _value(hass, "last_price_import")
    assert float(price.state) == pytest.approx(26.9)
    assert price.attributes["quelle"] == "sensor"
    assert price.attributes["unit_of_measurement"] == "ct/kWh"
    assert float(_value(hass, "last_price_export").state) == pytest.approx(6.0)
    # Gemerkt bleibt der Preis der Entität ohne Aufschläge
    assert set(entry.runtime_data._prices["sensor.bezug"].values()) == {0.1}
    # Wiederholte Läufe und "Neu berechnen" rechnen nichts doppelt
    await _next_hours(hass, entry, freezer)
    await entry.runtime_data.async_recalculate()
    await hass.async_block_till_done()
    assert _total(hass) == pytest.approx(priced, abs=0.01)
    await _set_options(hass, entry, price_components=[])
    assert _total(hass) == pytest.approx(base, abs=0.01)


async def test_final_prices_stay_unchanged(ha, hass: HomeAssistant, freezer) -> None:
    """Festpreis und eingetragener Zeitraum sind Endpreise."""
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))
    await _recent(hass, hours=48)
    entry = await _entry(hass)
    before = _total(hass)
    items = [_surcharge(15), {"type": pc.EXPORT_DEDUCTION, "value": 5, "start": "2020-01-01"}]
    await _set_options(hass, entry, price_components=items)
    assert _total(hass) == pytest.approx(before)
    await _set_options(hass, entry, price_corrections=[
        {"kind": "import", "start": _since(), "end": "2099-01-01", "price": 30}
    ])
    assert _total(hass) == pytest.approx(before)


async def test_last_price_without_entity(ha, hass: HomeAssistant) -> None:
    await _recent(hass, hours=48)
    entry = await _entry(hass, feed_in_from="2099-01-01")
    price, export = _value(hass, "last_price_import"), _value(hass, "last_price_export")
    assert (price.state, price.attributes["quelle"]) == ("30.0", "fixed")
    assert (export.state, export.attributes["quelle"]) == ("0.0", "before_feed_in")
    until = dt_util.utc_from_timestamp(entry.runtime_data._ledger.until)
    assert dt_util.parse_datetime(price.attributes["stunde"]) == until - timedelta(hours=1)


async def test_monthly_fee(ha, hass: HomeAssistant, freezer) -> None:
    entry = await _market(hass, freezer)
    before = _total(hass)
    daily = dict(entry.runtime_data._state["daily"])
    items = [{"type": pc.EXPORT_FEE, "value": 30, "start": "2020-01-01"}]
    await _set_options(hass, entry, price_components=items)
    expected = sum(pc.PriceComponents(items).fees(
        date.fromisoformat(min(daily)), date.fromisoformat(max(daily))).values())
    assert expected > 2
    assert _total(hass) == pytest.approx(before - expected, abs=0.01)
    for _ in range(5):
        await _next_hours(hass, entry, freezer)
    assert _total(hass) == pytest.approx(before - expected, abs=0.01)
    # Nicht vor der Inbetriebnahme
    today = dt_util.now().date()
    await _set_options(hass, entry, commissioning_date=today.isoformat())
    fee = pc.PriceComponents(items).fees(today, today)[today.isoformat()]
    assert _total(hass) == pytest.approx(daily[today.isoformat()] - fee, abs=0.01)


async def test_fee_is_not_deducted_twice_without_energy_file(
    ha, hass: HomeAssistant, freezer
) -> None:
    fee = {"type": pc.EXPORT_FEE, "value": 30, "start": "2020-01-01"}
    entry = await _market(hass, freezer, price_components=[fee])
    coordinator = entry.runtime_data
    before = _total(hass)
    # Tage ohne Statistik, wie nach einer neuen Datenbank
    daily, fees = coordinator._state["daily"], coordinator._state["fees"]
    first = date.fromisoformat(min(daily))
    for i in range(1, 4):
        day = (first - timedelta(days=i)).isoformat()
        daily[day], fees[day] = 4.0, 1.0
    coordinator._ledger_store._closed = True
    await coordinator._ledger_store._store.async_remove()
    await coordinator._store.async_save(coordinator._state)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    per_day = [pc.PriceComponents([fee]).fees(d, d)[d.isoformat()]
               for d in (first - timedelta(days=i) for i in range(1, 4))]
    assert _total(hass) == pytest.approx(before + 3 * 5.0 - sum(per_day), abs=0.01)


def test_payback_date_after_falling_below_costs() -> None:
    today = date(2026, 12, 23)
    daily = {"2026-12-20": 5.0, "2026-12-21": 6.0, "2026-12-22": -2.0, "2026-12-23": 0.0}
    assert calc.payback_date(daily, 0, 10, today) > today
    assert calc.payback_date({**daily, "2026-12-23": 2.0}, 0, 10, today) == date(2026, 12, 21)
    assert calc.payback_date(daily, 10, 10, date(2026, 12, 23)) == date(2026, 12, 20)


@pytest.mark.parametrize("zone", ["Europe/Berlin", "Asia/Kolkata"])
async def test_fee_only_for_days_with_values(ha, hass: HomeAssistant, freezer, zone) -> None:
    """Junge Anlage: stündliche Läufe ziehen dieselben Tage ab wie eine Neubewertung."""
    await hass.config.async_set_time_zone(zone)
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=22, minutes=20))
    start = dt_util.utcnow().replace(minute=0, second=0) - timedelta(hours=5)
    for sid, per_hour in (("pv", 1.0), ("grid_in", 0.5), ("grid_out", 0.4)):
        _import(hass, f"sensor.{sid}", "kWh", "energy", start, 40, per_hour)
    await async_wait_recording_done(hass)
    await async_set_dashboard(hass, [{"type": "solar", "stat_energy_from": "sensor.pv"}, LEGACY])
    fee = {"type": pc.EXPORT_FEE, "value": 30, "start": "2020-01-01"}
    entry = await _entry(hass, price_components=[fee])
    first = dt_util.now().date().isoformat()
    for _ in range(6):
        await _next_hours(hass, entry, freezer)
        coordinator = entry.runtime_data
        daily = dict(coordinator._state["daily"])
        assert min(daily) == first
        last = coordinator._ledger.until - 3600
        assert max(daily) == dt_util.as_local(
            dt_util.utc_from_timestamp(last)).date().isoformat()
        coordinator._state["signature"] = ""
        await coordinator.async_refresh()
        assert coordinator._state["daily"] == pytest.approx(daily)


async def _add(hass, entry, choice, **values):
    result = await _menu(hass, entry, "market_price")
    assert result["type"] == "menu"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": choice}
    )
    assert result["type"] == "form"
    return await hass.config_entries.options.async_configure(result["flow_id"], values)


async def test_dialogs(ha, hass: HomeAssistant, freezer) -> None:
    entry = await _market(hass, freezer)
    since = _since()
    result = await _add(hass, entry, "import_surcharge", value=8, start=since, time_from="17:00:00")
    assert result["errors"] == {"time_to": "time_incomplete"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"value": 8, "start": since, "end": "2020-01-01"}
    )
    assert result["errors"] == {"end": "end_before_start"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"value": 8, "start": since, "months": ["1", "2"]}
    )
    assert result["type"] == "create_entry"
    month = dt_util.now().date().isoformat()[:7]
    for choice, values in (
        ("import_vat", {"value": 19, "start": since}),
        ("export_premium", {"month": month, "value": 3}),
        ("export_premium", {"month": month, "value": 4}),
        ("export_deduction", {"value": 1, "start": since}),
        ("export_fee", {"value": 2, "start": since}),
    ):
        assert (await _add(hass, entry, choice, **values))["type"] == "create_entry"
        await hass.async_block_till_done(wait_background_tasks=True)
    items = entry.options["price_components"]
    assert [(i["type"], i["value"]) for i in items] == [
        ("import_surcharge", 8), ("import_vat", 19), ("export_premium", 4),
        ("export_deduction", 1), ("export_fee", 2),
    ]

    # Einstellungen speichern lässt die Einträge stehen
    result = await _menu(hass, entry, "settings")
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"investment": 5000, "start_savings": 0, "price_import": 30, "price_export": 8},
    )
    assert entry.options["price_components"] == items

    result = await _add(hass, entry, "end_surcharge", entries=["0"], end="2020-01-01")
    assert result["errors"] == {"end": "end_before_start"}
    today = dt_util.now().date().isoformat()
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"entries": ["0"], "end": today}
    )
    assert entry.options["price_components"][0]["end"] == today

    await _add(hass, entry, "remove_component", remove=["1", "2", "3", "4"])
    assert [i["type"] for i in entry.options["price_components"]] == ["import_surcharge"]
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_duplicate_and_equal_times(ha, hass: HomeAssistant, freezer) -> None:
    entry = await _market(hass, freezer)
    values = {"value": 8, "start": _since()}
    await _add(hass, entry, "import_surcharge", **values)
    result = await _add(hass, entry, "import_surcharge", **values)
    assert result["errors"] == {"base": "duplicate"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**values, "time_from": "08:00:00", "time_to": "08:00:00"}
    )
    assert result["errors"] == {"time_to": "time_equal"}
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_entries_need_an_entity(ha, hass: HomeAssistant, freezer) -> None:
    """Ohne Preis-Entität bliebe der Eintrag ohne Wirkung. Die Gebühr zählt immer."""
    freezer.move_to(dt_util.start_of_local_day() + timedelta(hours=12, minutes=30))
    await _recent(hass, hours=48)
    entry = await _entry(hass)
    for choice in ("import_surcharge", "import_vat", "export_premium", "export_deduction"):
        result = await _menu(hass, entry, "market_price")
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": choice}
        )
        assert result["type"] == "abort"
        assert result["reason"] == f"no_{choice.split('_')[0]}_entity"
    result = await _add(hass, entry, "export_fee", value=2, start=_since())
    assert result["type"] == "create_entry"
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize("answer", ["end", "keep"])
async def test_new_entity_asks_about_entries(ha, hass: HomeAssistant, freezer, answer) -> None:
    """Wechsel zu Endpreisen: alte Tage behalten die Aufschläge, neue nur auf Wunsch."""
    since = _since()
    today = dt_util.now().date().isoformat()
    items = [
        {"type": pc.IMPORT_VAT, "value": 19, "start": since},
        _surcharge(15) | {"start": since},
        {"type": pc.EXPORT_DEDUCTION, "value": 1, "start": since},
        {"type": pc.EXPORT_FEE, "value": 3, "start": since},
    ]
    entry = await _market(hass, freezer, price_components=items)
    _import_mean(hass, "sensor.endpreis", "ct/kWh", 10.0,
                 dt_util.utcnow().replace(minute=0, second=0) - timedelta(hours=48))
    await async_wait_recording_done(hass)
    before = dict(entry.runtime_data._state["daily"])
    result = await _menu(hass, entry, "settings")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"investment": 5000, "start_savings": 0, "price_import": 30, "price_export": 8,
         "price_import_entity": "sensor.endpreis", "price_from": today},
    )
    assert result["step_id"] == "import_entity_changed"
    assert "19" in result["description_placeholders"]["entries"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"keep": answer})
    assert result["step_id"] == "export_entity_changed"  # Feld geleert, Gebühr liefe weiter
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"keep": answer})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done(wait_background_tasks=True)
    after = entry.runtime_data._state["daily"]
    assert {d: after[d] for d in before if d < today} == pytest.approx(
        {d: v for d, v in before.items() if d < today}
    )
    active = pc.active_components(
        entry.options["price_components"], "import", dt_util.now().date()
    )
    assert bool(active) is (answer == "keep")
    hours = entry.runtime_data._state["day_counts"][today]["import_sensor"]
    price = 0.10 if answer == "end" else 0.269
    export = entry.runtime_data._state["day_counts"][today]
    assert "export_sensor" not in export or export["export_sensor"] <= hours
    c = pc.PriceComponents(entry.options["price_components"])
    assert c.import_price(0.10, _at(12, day=today)) == pytest.approx(price)
    fees = c.fees(dt_util.now().date(), dt_util.now().date())
    assert bool(fees) is (answer == "keep")


async def test_cleared_entity_ends_entries_today(ha, hass: HomeAssistant, freezer) -> None:
    """Ein geleertes Feld gilt ab heute, auch wenn zugleich ein altes Datum gesetzt wird."""
    fee = {"type": pc.EXPORT_FEE, "value": 3, "start": _since()}
    entry = await _market(hass, freezer, price_components=[fee])
    result = await _menu(hass, entry, "settings")
    earlier = (dt_util.now().date() - timedelta(days=1)).isoformat()
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"investment": 5000, "start_savings": 0, "price_import": 30, "price_export": 8,
         "price_import_entity": "sensor.bezug", "price_from": earlier},
    )
    assert result["step_id"] == "export_entity_changed"
    await hass.config_entries.options.async_configure(result["flow_id"], {"keep": "end"})
    assert entry.options["price_components"] == [
        fee, {"type": pc.EXPORT_FEE, "value": 0, "start": dt_util.now().date().isoformat()}
    ]
    await hass.async_block_till_done(wait_background_tasks=True)


def test_end_components() -> None:
    items = [
        _surcharge(1), _surcharge(2) | {"start": "2027-02-01"}, _surcharge(3, end="2026-02-01"),
        {"type": pc.IMPORT_VAT, "value": 19, "start": "2026-01-01"},
        {"type": pc.IMPORT_VAT, "value": 16, "start": "2027-03-01"},
        {"type": pc.EXPORT_FEE, "value": 3, "start": "2026-01-01"},
    ]
    day = date(2027, 1, 1)
    ended = pc.end_components(items, "import", day)
    assert not pc.active_components(ended, "import", day)
    assert pc.active_components(ended, "export", day)
    old, new = pc.PriceComponents(items), pc.PriceComponents(ended)
    for text in ("2026-01-15", "2026-12-31"):
        assert new.import_price(0.1, _at(9, day=text)) == old.import_price(0.1, _at(9, day=text))
    assert new.import_price(0.1, _at(9, day="2027-04-01")) == 0.1


def test_translations_are_complete() -> None:
    """Alle Dialoge und Menüpunkte haben in beiden Sprachen Texte."""
    base = Path(pc.__file__).parent

    def keys(value, path=""):
        if not isinstance(value, dict):
            return {path}
        return set().union(*(keys(v, f"{path}.{k}") for k, v in value.items()))

    texts = [json.loads((base / f).read_text()) for f in
             ("strings.json", "translations/en.json", "translations/de.json")]
    assert texts[0] == texts[1]
    assert keys(texts[1]) == keys(texts[2])
    for step in (*texts[2]["options"]["step"]["init"]["menu_options"],
                 *texts[2]["options"]["step"]["market_price"]["menu_options"]):
        assert step in texts[2]["options"]["step"]
