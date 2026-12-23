"""Reine Rechenlogik, ohne Home-Assistant-Abhängigkeiten (testbar)."""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from datetime import date, timedelta
import math
from typing import Any


@dataclass
class HourData:
    """Energiemengen (kWh) und Geldwerte einer Stunde."""

    start: float  # UTC-Timestamp des Stundenbeginns
    pv: float = 0.0
    grid_import: float = 0.0
    grid_export: float = 0.0
    battery_charge: float = 0.0
    battery_discharge: float = 0.0
    # Eigene Preis-Sensoren (€/kWh, bereits umgerechnet)
    sensor_import_price: float | None = None
    sensor_export_price: float | None = None
    # Hausverbrauch (kWh) aus dem Energie-Dashboard. None: PV-Formel verwenden
    # (kein Hausverbrauch im Dashboard oder Stunde vor dessen erster Statistik).
    house: float | None = None

    def self_consumption_checked(self) -> tuple[float, str]:
        """Selbst genutzter Strom (kWh) und wie er ermittelt wurde.

        Bewusst ohne Begrenzung auf 0 und ohne Sonderbehandlung fehlender
        Stunden: Home Assistant rechnet die Energie einer fehlenden Stunde der
        nächsten vorhandenen Stunde zu, netzgeladener Batteriestrom hebt sich
        über Laden und Entladen auf. Über mehrere Stunden stimmt die Summe.
        """
        if self.house is not None:
            return self.house - self.grid_import, "self_house"
        value = (
            self.pv - self.grid_export - self.battery_charge + self.battery_discharge
        )
        return value, "self_pv"

    @property
    def self_consumption(self) -> float:
        return self.self_consumption_checked()[0]


@dataclass
class PriceSettings:
    """Preis-Konfiguration."""

    fixed_import: float
    fixed_export: float
    own_prices_from: float  # UTC-Timestamp, ab dem eigene Preise gelten
    feed_in_from: float | None = None  # vorher keine Einspeisevergütung


@dataclass
class PriceState:
    """Laufender Zustand (wird gespeichert)."""

    last_import_price: float | None = None
    last_export_price: float | None = None
    source_counts: dict[str, int] = field(default_factory=dict)

    def count(self, key: str) -> None:
        self.source_counts[key] = self.source_counts.get(key, 0) + 1


def hour_prices(h: HourData, cfg: PriceSettings, st: PriceState) -> tuple[float, float]:
    """Bezugs- und Einspeisepreis (€/kWh) für eine Stunde.

    Preise kommen nie aus dem Energie-Dashboard. Vor `own_prices_from` gilt der
    Festpreis, danach die Preis-Entität und ohne bekannten Wert der Festpreis.
    """
    own = h.start >= cfg.own_prices_from
    if own and h.sensor_import_price is not None:
        ip = h.sensor_import_price
        st.count("import_sensor")
    else:
        ip = cfg.fixed_import
        st.count("import_fixed")
    if own and h.sensor_export_price is not None:
        ep = h.sensor_export_price
        st.count("export_sensor")
    else:
        ep = cfg.fixed_export
        st.count("export_fixed")
    return ip, ep


def hour_savings(h: HourData, cfg: PriceSettings, st: PriceState) -> float:
    """Ersparnis einer Stunde in €."""
    ip, ep = hour_prices(h, cfg, st)
    if cfg.feed_in_from is not None and h.start < cfg.feed_in_from:
        ep = 0.0  # Einspeisung vor Beginn der Vergütung bringt nichts
        st.count("export_before_feed_in")
    self_kwh, how = h.self_consumption_checked()
    st.count(how)
    return self_kwh * ip + h.grid_export * ep


def parse_number(value: Any) -> float | None:
    """Zahl oder None, wenn der Wert keine endliche Zahl ist (z. B. nan, unavailable)."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def convert_price(value: float, unit: Any) -> float:
    """Rechnet einen Preis nach €/kWh um (ct/kWh, €/MWh, €/Wh).

    Ohne (lesbare) Einheit: Werte ab 1 gelten als ct/kWh (kein realer Strompreis liegt
    bei 1 €/kWh), kleinere als €/kWh.
    """
    if not unit or not isinstance(unit, str):
        return value / 100 if abs(value) >= 1 else value
    u = unit.lower().replace(" ", "")
    if "ct" in u or "cent" in u:
        value /= 100
    if u.endswith("/mwh"):
        value /= 1000
    elif u.endswith("/wh"):
        value *= 1000
    return value


@dataclass
class Summary:
    total: float
    percent: float | None
    remaining: float
    today: float
    month: float
    year: float
    payback_date: date | None


def summarize(
    daily: dict[str, float],
    start_savings: float,
    investment: float,
    today: date,
) -> Summary:
    """Fasst die Tageswerte zu den Sensorwerten zusammen."""
    total = start_savings + sum(daily.values())
    percent = total / investment * 100 if investment > 0 else None
    remaining = max(0.0, investment - total)

    t_key = today.isoformat()
    m_key = t_key[:7]
    y_key = t_key[:4]
    s_today = daily.get(t_key, 0.0)
    s_month = sum(v for k, v in daily.items() if k.startswith(m_key))
    s_year = sum(v for k, v in daily.items() if k.startswith(y_key))

    return Summary(
        total=total,
        percent=percent,
        remaining=remaining,
        today=s_today,
        month=s_month,
        year=s_year,
        payback_date=payback_date(daily, start_savings, investment, today),
    )


def payback_date(
    daily: dict[str, float], start_savings: float, investment: float, today: date
) -> date | None:
    """Tag der Amortisation: tatsächlich erreicht oder hochgerechnet."""
    if investment <= 0:
        return None
    keys = sorted(daily)

    # Schon erreicht? Dann den Tag des Überschreitens liefern.
    running = start_savings
    if running >= investment:
        return date.fromisoformat(keys[0]) if keys else today
    for k in keys:
        running += daily[k]
        if running >= investment:
            return date.fromisoformat(k)

    if not keys:
        return None
    # Hochrechnung: Ø der letzten 365 Tage (bzw. der bisherigen Laufzeit).
    window_start = today - timedelta(days=364)
    first = date.fromisoformat(keys[0])
    span_start = max(window_start, first)
    days = (today - span_start).days + 1
    window_sum = sum(
        v for k, v in daily.items() if span_start <= date.fromisoformat(k) <= today
    )
    if days <= 0 or window_sum <= 0:
        return None
    per_day = window_sum / days
    remaining = investment - running
    try:
        return today + timedelta(days=math.ceil(remaining / per_day))
    except (OverflowError, ValueError):
        return None  # Datum hinter dem Jahr 9999 lässt sich nicht darstellen


def resolve_entity_price(
    hour_start: float,
    stat_mean: float | None,
    history_value: float | None,
    memory: dict[str, float],
    memory_keys: list[int],
    current_value: float | None,
    current_since: float | None,
) -> tuple[float | None, str]:
    """Preis einer Preis-Entität für eine Stunde (€/kWh) und seine Quelle.

    Ein gesetzter Wert gilt ab der Stunde, in der er gesetzt wurde, bis zur
    nächsten Änderung, auch wenn der Recorder den Verlauf längst gelöscht hat.
    Reihenfolge: Langzeitstatistik, Zustandsverlauf, gemerkter Preis dieser
    Stunde, aktueller Wert (wenn vor Stundenende gesetzt), zuletzt gemerkter
    früherer Preis. None: kein Wert bekannt, dann gilt der Festpreis.
    """
    if stat_mean is not None:
        return stat_mean, "statistic"
    if history_value is not None:
        return history_value, "history"
    key = str(int(hour_start))
    if key in memory:
        return memory[key], "memory"
    hour_end = hour_start + 3600
    if current_value is not None and current_since is not None and current_since < hour_end:
        return current_value, "current"
    i = bisect.bisect_left(memory_keys, int(hour_start))
    if i:
        return memory[str(memory_keys[i - 1])], "carried"
    return None, "none"


# Preise, die als realistisch gelten (1 bis 200 ct/kWh). Dient nur dazu, eine
# versehentlich falsche Einheit von einem echten Einheitenwechsel zu trennen.
_PLAUSIBLE_PRICE = (0.01, 2.0)


def correct_mistaken_units(rows: list[tuple[float, float, Any]]) -> list[tuple[float, float]]:
    """Rechnet einen Preisverlauf (Zeit, Zahl, Einheit) in (Zeit, €/kWh) um.

    Bleibt die Zahl gleich und ändert sich nur die Einheit, war die alte Einheit
    ein Versehen (28 €/kWh -> 28 ct/kWh). Werte davor mit dieser Einheit bekommen
    die neue, wenn sie nur damit realistisch sind. So bleibt ein richtiger alter
    Preis (0,25 €/kWh) auch dann stehen, wenn jemand Einheit und Zahl in zwei
    Schritten umstellt.
    """
    result: list[tuple[float, float]] = []
    corrected_unit: Any = None
    mistaken_unit: Any = None
    active = False
    for i in range(len(rows) - 1, -1, -1):
        when, number, unit = rows[i]
        if i + 1 < len(rows) and rows[i + 1][1] == number and rows[i + 1][2] != unit:
            if not (active and unit == mistaken_unit):
                corrected_unit, mistaken_unit, active = rows[i + 1][2], unit, True
        elif active and unit != mistaken_unit:
            active = False
        price = convert_price(number, unit)
        if active:
            corrected = convert_price(number, corrected_unit)
            if not _is_plausible(price) and _is_plausible(corrected):
                price = corrected
        result.append((when, price))
    result.reverse()
    return result


def _is_plausible(price: float) -> bool:
    return _PLAUSIBLE_PRICE[0] <= abs(price) <= _PLAUSIBLE_PRICE[1]


def is_valid_state(stored: Any) -> bool:
    """Prüft einen geladenen Rechenstand auf Aufbau und endliche Zahlen."""
    if not isinstance(stored, dict) or not isinstance(stored.get("signature"), str):
        return False
    if not is_timestamp(stored.get("installed_at")):
        return False
    for key in ("processed_until", "history_start", "house_first"):
        if stored.get(key) is not None and not is_timestamp(stored[key]):
            return False
    counts = stored.get("source_counts")
    if not isinstance(counts, dict) or not all(_is_number(v) for v in counts.values()):
        return False
    daily = stored.get("daily")
    if not isinstance(daily, dict):
        return False
    for day, value in daily.items():
        try:
            date.fromisoformat(day)
        except (TypeError, ValueError):
            return False
        if not _is_number(value):
            return False
    return math.isfinite(sum(daily.values()))


def clean_price_memory(stored: Any) -> tuple[dict[str, dict[str, float]], int]:
    """Gemerkte Preise ohne ungültige Einträge und die Zahl der verworfenen."""
    result: dict[str, dict[str, float]] = {"import": {}, "export": {}}
    dropped = 0
    for kind, memory in result.items():
        entries = stored.get(kind) if isinstance(stored, dict) else None
        if not isinstance(entries, dict):
            dropped += 1
            continue
        for key, value in entries.items():
            if _is_hour_key(key) and _is_number(value):
                memory[key] = value
            else:
                dropped += 1
    return result, dropped


def _is_hour_key(key: Any) -> bool:
    """Schlüssel der Preisdatei: Sekunden seit 1970 ohne führende Nullen."""
    return isinstance(key, str) and key.isdecimal() and str(int(key)) == key


def is_timestamp(value: Any) -> bool:
    return _is_number(value) and 0 < value < 1e10


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )
