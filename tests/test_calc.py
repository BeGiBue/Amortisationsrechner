"""Tests der reinen Rechenlogik (ohne Home Assistant lauffähig)."""

from datetime import date
import importlib.util
from pathlib import Path
import sys

import pytest

_spec = importlib.util.spec_from_file_location(
    "calc",
    Path(__file__).parents[1] / "custom_components" / "pv_amortisation" / "calc.py",
)
calc = importlib.util.module_from_spec(_spec)
sys.modules["calc"] = calc  # dataclasses brauchen das Modul in sys.modules
_spec.loader.exec_module(calc)

from functools import partial

H = calc.HourData
CFG = calc.PriceSettings(fixed_import=0.30, fixed_export=0.08, own_prices_from=1000.0)


def test_self_consumption_with_battery():
    h = H(start=0, pv=5, grid_export=2, battery_charge=1, battery_discharge=0.5)
    assert h.self_consumption == 2.5


def test_grid_charged_battery_cancels_out():
    night = H(start=0, battery_charge=2)
    morning = H(start=3600, battery_discharge=2)
    assert night.self_consumption + morning.self_consumption == 0


def test_before_date_uses_dashboard_cost():
    st = calc.PriceState()
    h = H(start=0, pv=2, grid_import=1, cost=0.40, cost_kwh=1,
          grid_export=1, compensation=0.07, compensation_kwh=1)
    # Eigenverbrauch 1 kWh * 0,40 + Einspeisung 1 kWh * 0,07
    assert abs(calc.hour_savings(h, CFG, st) - 0.47) < 1e-9
    assert st.last_import_price == 0.40


def test_before_date_without_import_uses_last_price():
    st = calc.PriceState(last_import_price=0.35)
    h = H(start=0, pv=1)
    ip, _ = calc.hour_prices(h, CFG, st)
    assert ip == 0.35


def test_before_date_without_any_cost_uses_fixed():
    st = calc.PriceState()
    ip, ep = calc.hour_prices(H(start=0, pv=1), CFG, st)
    assert (ip, ep) == (0.30, 0.08)


def test_after_date_sensor_wins_over_dashboard():
    st = calc.PriceState()
    h = H(start=2000, pv=1, cost=0.5, cost_kwh=1, sensor_import_price=0.22)
    ip, ep = calc.hour_prices(h, CFG, st)
    assert ip == 0.22
    assert ep == 0.08  # kein Einspeise-Sensor -> Festpreis


def test_after_date_without_sensor_uses_fixed():
    ip, _ = calc.hour_prices(H(start=2000, cost=0.5, cost_kwh=1), CFG, calc.PriceState())
    assert ip == 0.30


def test_convert_price_units():
    assert calc.convert_price(30, "ct/kWh") == 0.30
    assert calc.convert_price(120, "EUR/MWh") == 0.12
    assert calc.convert_price(0.3, "€/kWh") == 0.3
    assert calc.convert_price(28, None) == 0.28  # ohne Einheit, >= 1 -> ct
    assert calc.convert_price(0.28, None) == 0.28


def test_summary_and_forecast():
    daily = {"2026-01-01": 2.0, "2026-06-30": 3.0, "2026-12-19": 1.0}
    s = calc.summarize(daily, start_savings=100, investment=1000, today=date(2026, 12, 19))
    assert s.total == 106
    assert round(s.percent, 1) == 10.6
    assert s.remaining == 894
    assert s.today == 1.0 and s.month == 1.0 and s.year == 6.0
    # 6 € in 353 Tagen -> Rest 894 € dauert 52599 Tage
    assert s.payback_date is not None and s.payback_date.year > 2100


def test_payback_already_reached():
    daily = {"2026-01-01": 600.0, "2026-02-01": 500.0}
    d = calc.payback_date(daily, 0, 1000, date(2026, 12, 19))
    assert d == date(2026, 2, 1)


def test_no_feed_in_before_start_date():
    cfg = calc.PriceSettings(fixed_import=0.30, fixed_export=0.08,
                             own_prices_from=0.0, feed_in_from=7200.0)
    st = calc.PriceState()
    before = H(start=0, pv=2, grid_export=1)       # 1 kWh Eigenverbrauch, 1 kWh Einspeisung
    after = H(start=7200, pv=2, grid_export=1)
    assert calc.hour_savings(before, cfg, st) == pytest.approx(0.30)
    assert calc.hour_savings(after, cfg, st) == pytest.approx(0.38)
    assert st.source_counts["export_before_feed_in"] == 1


def test_no_clamping_without_house_sensor():
    # Netzladen der Batterie: Stunde negativ, gleicht sich beim Entladen aus
    night = calc.HourData(start=0, battery_charge=2)
    morning = calc.HourData(start=3600, battery_discharge=2)
    assert night.self_consumption_checked() == (-2.0, "self_pv")
    assert night.self_consumption + morning.self_consumption == 0


def test_house_mode():
    h = H(start=0, pv=5, grid_export=3, house=2.5, grid_import=0.5)
    assert h.self_consumption_checked() == (2.0, "self_house")


def test_house_gap_counts_import_as_negative():
    # Lücke im Hausverbrauch: HA schlägt die Energie der nächsten Stunde zu
    gap = H(start=0, house=0.0, grid_import=0.5)
    nxt = H(start=3600, house=2.2, grid_import=0.5)
    assert gap.self_consumption + nxt.self_consumption == pytest.approx(1.2)


def test_resolve_entity_price_order():
    r = calc.resolve_entity_price
    mem = {"0": 0.20, "3600": 0.21}
    keys = [0, 3600]
    assert r(7200, 0.30, 0.31, mem, keys, 0.40, 0) == (0.30, "statistic")
    assert r(7200, None, 0.31, mem, keys, 0.40, 0) == (0.31, "history")
    assert r(3600, None, None, mem, keys, 0.40, 0) == (0.21, "memory")
    # aktueller Wert, schon vor Stundenende gesetzt
    assert r(7200, None, None, mem, keys, 0.40, 7200 + 2220) == (0.40, "current")
    # aktueller Wert erst später gesetzt (z. B. nach Neustart): letzter gemerkter
    assert r(7200, None, None, mem, keys, 0.40, 20000) == (0.21, "carried")
    assert r(7200, None, None, {}, [], None, None) == (None, "none")
