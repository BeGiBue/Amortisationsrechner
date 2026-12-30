"""Aufschläge, Mehrwertsteuer, Marktprämie und Gebühren zum Preis einer Entität.

Ohne Home Assistant. Die Einträge gelten nur für Stunden, die mit einer
Preis-Entität bewertet werden, die den Börsenpreis liefert. Festpreise, für einen
Zeitraum eingetragene Preise und Entitäten mit Endpreis bleiben unverändert.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from typing import Any

# Bezug: mehrere Aufschläge (ct/kWh, brutto) werden addiert
IMPORT_SURCHARGE = "import_surcharge"
# Bezug: Mehrwertsteuer (%) auf den Preis der Entität
IMPORT_VAT = "import_vat"
# Einspeisung: Marktprämie (ct/kWh) eines Monats
EXPORT_PREMIUM = "export_premium"
# Einspeisung: Abzug des Direktvermarkters (ct/kWh)
EXPORT_DEDUCTION = "export_deduction"
# Einspeisung: Gebühr des Direktvermarkters (€ pro Monat)
EXPORT_FEE = "export_fee"

DAY_MINUTES = 1440


def add_component(items: list[dict[str, Any]], new: dict[str, Any]) -> list[dict[str, Any]]:
    """Neuer Eintrag. Außer bei Aufschlägen ersetzt er den mit gleichem Beginn oder Monat."""
    if new["type"] != IMPORT_SURCHARGE:
        items = [
            item
            for item in items
            if item["type"] != new["type"]
            or (item.get("start"), item.get("month")) != (new.get("start"), new.get("month"))
        ]
    return [*items, new]


def has_entries(items: list[dict[str, Any]], side: str) -> bool:
    """True, wenn Einträge den Preis der Entität für "import" oder "export" ändern."""
    return any(
        item["type"].startswith(side) and item["type"] != EXPORT_FEE for item in items
    )


def fee_active(items: list[dict[str, Any]], day: date) -> bool:
    """True, wenn an diesem Tag oder später eine Monatsgebühr gilt."""
    key = day.isoformat()
    fees = sorted((i["start"], i["value"]) for i in items if i["type"] == EXPORT_FEE)
    current = [value for start, value in fees if start <= key][-1:]
    return any([*current, *(value for start, value in fees if start > key)])


def end_fee(items: list[dict[str, Any]], day: str) -> list[dict[str, Any]]:
    """Ab diesem Tag keine Monatsgebühr mehr."""
    kept = [i for i in items if i["type"] != EXPORT_FEE or i["start"] < day]
    if any(i["type"] == EXPORT_FEE for i in kept):
        kept.append({"type": EXPORT_FEE, "value": 0, "start": day})
    return kept


class PriceComponents:
    """Wertet die Einträge für einzelne Stunden und Tage aus."""

    def __init__(self, items: list[dict[str, Any]]) -> None:
        by_type: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            by_type.setdefault(item["type"], []).append(item)
        self._surcharges = [
            (
                item["start"],
                item.get("end") or "9999-12-31",
                {int(month) for month in item.get("months") or ()},
                _minutes(item.get("time_from")),
                _minutes(item.get("time_to")),
                item["value"],
            )
            for item in by_type.get(IMPORT_SURCHARGE, ())
        ]
        self._premiums = {
            item["month"]: item["value"] for item in by_type.get(EXPORT_PREMIUM, ())
        }
        # Der Eintrag mit dem spätesten Beginn gilt bis zum nächsten
        self._steps = {
            kind: sorted((item["start"], item["value"]) for item in by_type.get(kind, ()))
            for kind in (IMPORT_VAT, EXPORT_DEDUCTION, EXPORT_FEE)
        }

    def _value(self, kind: str, day: str) -> float:
        value = 0.0
        for start, number in self._steps[kind]:
            if start > day:
                break
            value = number
        return value

    def import_price(self, price: float, local: datetime, minutes: int = 60) -> float:
        """Endpreis (€/kWh) aus dem Preis der Entität für den Abschnitt ab `local`."""
        day = local.date().isoformat()
        surcharge = 0.0
        for start, end, months, time_from, time_to, value in self._surcharges:
            if start <= day <= end and (not months or local.month in months):
                minute = local.hour * 60 + local.minute
                surcharge += value * _share(minute, minutes, time_from, time_to)
        return price * (1 + self._value(IMPORT_VAT, day) / 100) + surcharge / 100

    def export_price(self, price: float, local: datetime, minutes: int = 60) -> float:
        """Erlös (€/kWh) aus dem Preis der Entität für den Abschnitt ab `local`."""
        day = local.date().isoformat()
        premium = self._premiums.get(day[:7], 0.0)
        return price + (premium - self._value(EXPORT_DEDUCTION, day)) / 100

    def fees(self, first: date, last: date) -> dict[str, float]:
        """Anteilige Monatsgebühr (€) je Tag, nur Tage mit Gebühr."""
        result: dict[str, float] = {}
        if not self._steps[EXPORT_FEE]:
            return result
        day = max(first, date.fromisoformat(self._steps[EXPORT_FEE][0][0]))
        while day <= last:
            if fee := self._value(EXPORT_FEE, day.isoformat()):
                result[day.isoformat()] = fee / calendar.monthrange(day.year, day.month)[1]
            day += timedelta(days=1)
        return result


def _minutes(value: str | None) -> int | None:
    """"17:30:00" -> Minuten seit Mitternacht."""
    if not value:
        return None
    hour, minute = value.split(":")[:2]
    return int(hour) * 60 + int(minute)


def _share(minute: int, length: int, time_from: int | None, time_to: int | None) -> float:
    """Anteil des Abschnitts, der im Zeitfenster liegt (auch über Mitternacht)."""
    if time_from is None or time_to is None or time_from == time_to:
        return 1.0
    end = time_to if time_to > time_from else time_to + DAY_MINUTES
    overlap = sum(
        max(0, min(minute + length, end + shift) - max(minute, time_from + shift))
        for shift in (-DAY_MINUTES, 0, DAY_MINUTES)
    )
    return overlap / length
