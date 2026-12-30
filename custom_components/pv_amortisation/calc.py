"""Reine Rechenlogik, ohne Home-Assistant-Abhängigkeiten (testbar)."""

from __future__ import annotations

import bisect
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
import math
from typing import Any


@dataclass
class HourData:
    """Energiemengen (kWh) und Geldwerte einer Stunde oder Viertelstunde."""

    start: float  # UTC-Timestamp des Beginns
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
    # Festpreis dieser Stunde (€/kWh). None: der aus den Einstellungen.
    fixed_import_price: float | None = None
    fixed_export_price: float | None = None
    # Vom Nutzer für einen Zeitraum eingetragene Preise, Vorrang vor allem anderen
    corrected_import_price: float | None = None
    corrected_export_price: float | None = None
    # Zählerart -> Zahl der Statistik-Zeilen dieser Stunde
    rows: dict[str, int] = field(default_factory=dict)
    # Zähler mit Statistik-Zeile in dieser Stunde
    meters: set[str] = field(default_factory=set)
    # Eigenverbrauch und Einspeisung je Viertelstunde, falls bekannt
    quarters: list[tuple[float, float]] | None = None
    seconds: int = 3600  # Länge des Abschnitts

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
    feed_in_from: float | None = None  # vorher keine Einspeisevergütung


@dataclass
class PriceState:
    """Laufender Zustand (wird gespeichert)."""

    source_counts: dict[str, int] = field(default_factory=dict)

    weight: float = 1  # Länge des Abschnitts in Stunden

    def count(self, key: str) -> None:
        self.source_counts[key] = self.source_counts.get(key, 0) + self.weight


def hour_prices(h: HourData, cfg: PriceSettings, st: PriceState) -> tuple[float, float]:
    """Bezugs- und Einspeisepreis (€/kWh) für eine Stunde.

    Preise kommen nie aus dem Energie-Dashboard. Ein für den Zeitraum
    eingetragener Preis gilt immer, sonst der Preis der Entität und ohne
    Entität oder bekannten Wert der Festpreis.
    """
    if h.corrected_import_price is not None:
        ip = h.corrected_import_price
        st.count("import_corrected")
    elif h.sensor_import_price is not None:
        ip = h.sensor_import_price
        st.count("import_sensor")
    else:
        ip = cfg.fixed_import if h.fixed_import_price is None else h.fixed_import_price
        st.count("import_fixed")
    if h.corrected_export_price is not None:
        ep = h.corrected_export_price
        st.count("export_corrected")
    elif h.sensor_export_price is not None:
        ep = h.sensor_export_price
        st.count("export_sensor")
    else:
        ep = cfg.fixed_export if h.fixed_export_price is None else h.fixed_export_price
        st.count("export_fixed")
    if (
        cfg.feed_in_from is not None
        and h.start < cfg.feed_in_from
        and h.corrected_export_price is None
    ):
        ep = 0.0  # Einspeisung vor Beginn der Vergütung bringt nichts
        st.count("export_before_feed_in")
    return ip, ep


def final_prices(h: HourData, cfg: PriceSettings) -> dict[str, Any]:
    """Preise (€/kWh), mit denen die Stunde bewertet wurde, und woher sie kommen."""
    st = PriceState()
    ip, ep = hour_prices(h, cfg, st)
    sources = {}
    for key in st.source_counts:  # die letzte Zählung je Preisart entscheidet
        kind, _, source = key.partition("_")
        sources[f"{kind}_source"] = source
    return {"start": h.start, "import": ip, "export": ep, **sources}


def hour_savings(h: HourData, cfg: PriceSettings, st: PriceState) -> float:
    """Ersparnis eines Abschnitts in €."""
    st.weight = h.seconds / 3600
    ip, ep = hour_prices(h, cfg, st)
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
    provisional: bool  # Prognose mit weniger als 365 Tagen Daten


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
        provisional=total < investment and _days_of_data(daily, today) < 365,
    )


def _days_of_data(daily: dict[str, float], today: date) -> int:
    return (today - date.fromisoformat(min(daily))).days + 1 if daily else 0


def payback_date(
    daily: dict[str, float], start_savings: float, investment: float, today: date
) -> date | None:
    """Tag der Amortisation: tatsächlich erreicht oder hochgerechnet."""
    if investment <= 0:
        return None
    keys = sorted(daily)

    # Schon erreicht? Dann den Tag des Überschreitens liefern.
    # Eine Gebühr kann die Summe später wieder unter die Kosten drücken, dann
    # gilt erneut die Hochrechnung.
    total = start_savings + sum(daily.values())
    if total >= investment:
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
    remaining = investment - total
    try:
        return today + timedelta(days=math.ceil(remaining / per_day))
    except (OverflowError, ValueError):
        return None  # Datum hinter dem Jahr 9999 lässt sich nicht darstellen


def resolve_entity_price(
    hour_start: float,
    stat_mean: float | None,
    history_value: float | None,
    memory: dict[int, float],
    memory_keys: list[int],
    current_value: float | None,
    current_since: float | None,
    seconds: int = 3600,
    before: float | None = None,
    hour_mean: float | None = None,
) -> tuple[float | None, str]:
    """Preis einer Preis-Entität für einen Abschnitt (€/kWh) und seine Quelle.

    Ein gesetzter Wert gilt ab dem Abschnitt (Viertelstunde, sonst Stunde), in dem
    er gesetzt wurde, bis zur nächsten Änderung, auch wenn der Recorder den Verlauf
    längst gelöscht hat. Reihenfolge: Statistik genau dieses Abschnitts,
    Zustandsverlauf, gemerkter Preis, Stundenmittel (nur für Viertelstunden),
    aktueller Wert (wenn vor dem Ende gesetzt), zuletzt gemerkter früherer Preis
    (`before`: der letzte vor allen `memory_keys`). None: kein Wert bekannt, dann
    gilt der Festpreis.
    """
    if stat_mean is not None:
        return stat_mean, "statistic"
    if history_value is not None:
        return history_value, "history"
    key = int(hour_start)
    if key in memory:
        return memory[key], "memory"
    if hour_mean is not None:
        return hour_mean, "statistic"
    hour_end = hour_start + seconds
    if current_value is not None and current_since is not None and current_since < hour_end:
        return current_value, "current"
    i = bisect.bisect_left(memory_keys, int(hour_start))
    if i:
        return memory[memory_keys[i - 1]], "carried"
    if before is not None:
        return before, "carried"
    return None, "none"


def is_valid_state(stored: Any) -> bool:
    """Prüft einen geladenen Rechenstand auf Aufbau und endliche Zahlen."""
    if not isinstance(stored, dict) or not isinstance(stored.get("signature"), str):
        return False
    if not is_timestamp(stored.get("installed_at")):
        return False
    if stored.get("valued_until") is not None and not is_timestamp(stored["valued_until"]):
        return False
    if stored.get("value_from") is not None and not _is_day(stored["value_from"]):
        return False
    last = stored.get("last_prices")
    if last is not None and not (
        isinstance(last, dict)
        and is_timestamp(last.get("start"))
        and all(is_number(last.get(kind)) for kind in ("import", "export"))
    ):
        return False
    for key, valid in (
        ("day_counts", lambda v: isinstance(v, dict) and all(is_number(n) for n in v.values())),
        ("high_prices", _is_high_price),
        ("meters_seen", is_timestamp),
        ("fees", is_number),
        (
            "firsts",
            lambda v: isinstance(v, dict)
            and isinstance(v.get("ids"), list)
            and is_timestamp(v.get("first")),
        ),
    ):
        nested = stored.get(key, {})
        if not isinstance(nested, dict) or not all(valid(v) for v in nested.values()):
            return False
    statistics = stored.get("statistics")
    if statistics is not None and not (
        isinstance(statistics, dict) and is_number(statistics.get("sum"))
    ):
        return False
    stand = stored.get("stand")
    if stand is not None and not (
        isinstance(stand, list) and len(stand) == 2 and is_timestamp(stand[1])
    ):
        return False
    counts = stored.get("source_counts")
    if not isinstance(counts, dict) or not all(is_number(v) for v in counts.values()):
        return False
    daily = stored.get("daily")
    if not isinstance(daily, dict):
        return False
    for day, value in daily.items():
        if not _is_day(day) or not is_number(value):
            return False
    return math.isfinite(sum(daily.values()))


def _is_day(value: Any) -> bool:
    try:
        date.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    return True


def _is_high_price(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and isinstance(value.get("entity"), str)
        and all(is_number(value.get(k)) for k in ("price", "first", "last"))
    )


def clean_hours(entries: Any) -> tuple[dict[str, float], int]:
    """Preise je Stunde ohne ungültige Einträge und die Zahl der verworfenen."""
    if not isinstance(entries, dict):
        return {}, 1
    valid = {k: v for k, v in entries.items() if is_hour_key(k) and is_number(v)}
    return valid, len(entries) - len(valid)


def clean_price_memory(stored: Any) -> tuple[dict[str, dict[str, float]], int]:
    """Gemerkte Preise je Preisart, siehe clean_hours."""
    source = stored if isinstance(stored, dict) else {}
    cleaned = {kind: clean_hours(source.get(kind)) for kind in ("import", "export")}
    return {k: v[0] for k, v in cleaned.items()}, sum(v[1] for v in cleaned.values())


def step_value(steps: list[list[Any]], ts: float) -> Any:
    """Wert einer Liste [[gilt ab, Wert], …] zum Zeitpunkt ts."""
    i = bisect.bisect_right([step[0] for step in steps], ts)
    return steps[i - 1][1] if i else None


def set_step(steps: list[list[Any]], ts: float, value: Any) -> list[list[Any]]:
    """Neue Liste, in der ab ts `value` gilt. Spätere Einträge entfallen."""
    result = [list(step) for step in steps if step[0] < ts]
    if not result or result[-1][1] != value:
        result.append([ts, value])
    return result


def update_entity_steps(
    steps: list[list[Any]],
    entity: str | None,
    now_hour: float,
    start: float | None,
    start_changed: bool,
) -> list[list[Any]]:
    """Trägt ein, ab wann die gewählte Preis-Entität gilt (None: Festpreis).

    Normalerweise ab der laufenden Stunde. `start` ist das eingetragene Datum
    und bestimmt den Beginn der gewählten Entität, wenn es die erste ist oder der
    Nutzer das Datum geändert hat. Davor bleibt, was vorher galt.
    """
    base = steps or [[0, None]]
    first = not any(step[1] for step in base)
    if entity and start is not None and (start_changed or first):
        if base[-1][1] == entity:
            base = base[:-1] or [[0, None]]
        return set_step(base, start, entity)
    if base[-1][1] == entity:
        return base
    return set_step(base, now_hour, entity)


def corrected_price(corrections: list[dict[str, Any]], kind: str, day: str) -> float | None:
    """Für diesen Tag eingetragener Preis (€/kWh). Der neueste Eintrag gewinnt."""
    for item in reversed(corrections):
        if item["kind"] == kind and item["start"] <= day <= item["end"]:
            return item["price"] / 100
    return None


def silent_meters(
    hours_by_meter: dict[str, set[float]], limit: int = 24
) -> tuple[set[str], bool]:
    """Zähler ohne Werte in den letzten `limit` Stunden, in denen andere Werte hatten.

    Stunden, in denen kein Zähler Werte hat, zählen nicht: Dann lief vermutlich
    Home Assistant nicht. Der zweite Wert ist True, wenn überhaupt kein Zähler
    Werte hat.
    """
    active = set().union(*hours_by_meter.values())
    silent = {
        meter
        for meter, hours in hours_by_meter.items()
        if sum(ts > max(hours, default=0) for ts in active) >= limit
    }
    return silent, not active


def clean_steps(stored: Any, valid: Callable[[Any], bool]) -> tuple[list[list[Any]], int]:
    """Gespeicherte Liste [[gilt ab, Wert], …] ohne ungültige Einträge, deren Zahl."""
    if not isinstance(stored, list):
        return [], 0 if stored is None else 1
    steps = [
        step
        for step in stored
        if isinstance(step, list) and len(step) == 2 and is_number(step[0]) and valid(step[1])
    ]
    steps.sort(key=lambda step: step[0])
    if steps:
        steps[0] = [0, steps[0][1]]  # auch die Zeit davor braucht einen Wert
    return steps, len(stored) - len(steps)


def is_entity(value: Any) -> bool:
    return value is None or isinstance(value, str)


def is_hour_key(key: Any) -> bool:
    """Schlüssel der Preisdatei: Sekunden seit 1970 ohne führende Nullen."""
    return isinstance(key, str) and key.isdecimal() and str(int(key)) == key


def is_timestamp(value: Any) -> bool:
    return is_number(value) and 0 < value < 1e10


def is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )
