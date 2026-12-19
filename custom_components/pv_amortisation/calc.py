"""Reine Rechenlogik, ohne Home-Assistant-Abhängigkeiten (testbar)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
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
    # Welche Zähler für diese Stunde eine Statistik-Zeile haben
    has_pv: bool = False
    has_import: bool = False
    # Hausverbrauch (kWh); None = Modus "PV-Formel" bzw. Zeile fehlt
    house: float | None = None
    house_mode: bool = False

    def self_consumption_checked(self) -> tuple[float, str]:
        """Selbst genutzter Strom (kWh) und wie er ermittelt wurde.

        Netzgeladener Batteriestrom hebt sich in beiden Formeln über die
        Stunden auf; deshalb wird bei vollständigen Daten bewusst nicht auf 0
        begrenzt. Fehlt eine Zeile, wird vorsichtig gerechnet.
        """
        if self.house_mode:
            if self.house is None or not self.has_import:
                return 0.0, "self_missing_rows"  # unbekannt -> nur Einspeisung werten
            return self.house - self.grid_import, "self_house"
        value = (
            self.pv - self.grid_export - self.battery_charge + self.battery_discharge
        )
        if not self.has_pv:
            # Kein PV-Wert (z. B. Wechselrichter nachts offline): PV = 0 annehmen,
            # aber nie negativ werden lassen.
            return max(0.0, value), "self_pv_missing"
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
