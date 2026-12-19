"""Reine Rechenlogik, ohne Home-Assistant-Abhängigkeiten (testbar)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
import bisect
import math


@dataclass
class HourData:
    """Energiemengen (kWh) und Geldwerte einer Stunde."""

    start: float  # UTC-Timestamp des Stundenbeginns
    pv: float = 0.0
    grid_import: float = 0.0
    grid_export: float = 0.0
    battery_charge: float = 0.0
    battery_discharge: float = 0.0
    # Dashboard-Kosten: Summe der Kosten und der zugehörigen Bezugsmenge
    cost: float | None = None
    cost_kwh: float = 0.0
    compensation: float | None = None
    compensation_kwh: float = 0.0
    # Eigene Preis-Sensoren (€/kWh, bereits umgerechnet)
    sensor_import_price: float | None = None
    sensor_export_price: float | None = None
    # Hausverbrauch (kWh). None: PV-Formel verwenden (kein Hausverbrauch-Sensor
    # oder Stunde liegt vor dessen erster Statistik).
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

    Ab `own_prices_from`: Preis-Sensor -> Festpreis.
    Davor: Dashboard-Kosten -> zuletzt bekannter Dashboard-Preis -> Festpreis.
    """
    if h.start >= cfg.own_prices_from:
        if h.sensor_import_price is not None:
            ip = h.sensor_import_price
            st.count("import_sensor")
        else:
            ip = cfg.fixed_import
            st.count("import_fixed")
        if h.sensor_export_price is not None:
            ep = h.sensor_export_price
            st.count("export_sensor")
        else:
            ep = cfg.fixed_export
            st.count("export_fixed")
        return ip, ep

    if h.cost is not None and h.cost_kwh > 0:
        ip = h.cost / h.cost_kwh
        st.last_import_price = ip
        st.count("import_dashboard")
    elif st.last_import_price is not None:
        ip = st.last_import_price
        st.count("import_dashboard_last")
    else:
        ip = cfg.fixed_import
        st.count("import_fixed")

    if h.compensation is not None and h.compensation_kwh > 0:
        ep = h.compensation / h.compensation_kwh
        st.last_export_price = ep
        st.count("export_dashboard")
    elif st.last_export_price is not None:
        ep = st.last_export_price
        st.count("export_dashboard_last")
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


def convert_price(value: float, unit: str | None) -> float:
    """Rechnet einen Preis nach €/kWh um (ct/kWh, €/MWh, €/Wh).

    Ohne Einheit: Werte ab 1 gelten als ct/kWh (kein realer Strompreis liegt
    bei 1 €/kWh), kleinere als €/kWh.
    """
    if not unit:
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
    return today + timedelta(days=math.ceil(remaining / per_day))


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
