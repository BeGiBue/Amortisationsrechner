"""Beschriftung der Einträge in den Listen zum Löschen und Auswählen."""

from __future__ import annotations

from datetime import date
from typing import Any

from . import components

_MONTHS_DE = (
    "Januar Februar März April Mai Juni Juli August September Oktober November Dezember"
).split()
_MONTHS_EN = (
    "January February March April May June July August September October November December"
).split()
_NAMES = {
    components.IMPORT_SURCHARGE: ("Aufschlag Bezug", "Import surcharge", "ct/kWh"),
    components.IMPORT_VAT: ("Mehrwertsteuer Bezug", "Import VAT", "%"),
    components.EXPORT_PREMIUM: ("Marktprämie", "Market premium", "ct/kWh"),
    components.EXPORT_DEDUCTION: ("Abzug Einspeisung", "Export deduction", "ct/kWh"),
    components.EXPORT_FEE: ("Gebühr Direktvermarktung", "Direct marketing fee", "€/Monat"),
}


def _number(value: float, german: bool) -> str:
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return text.replace(".", ",") if german else text


def day_label(value: str, german: bool) -> str:
    return date.fromisoformat(value).strftime("%d.%m.%Y") if german else value


def month_label(month: str, german: bool) -> str:
    """"2026-12" -> "Dezember 2026"."""
    year, number = month.split("-")
    return f"{(_MONTHS_DE if german else _MONTHS_EN)[int(number) - 1]} {year}"


def correction_label(item: dict[str, Any], german: bool) -> str:
    """Z. B. "Strompreis 01.10.2026 bis 31.10.2026: 28,5 ct/kWh"."""
    names = ("Strompreis", "Electricity price")
    if item["kind"] == "export":
        names = ("Einspeisevergütung", "Feed-in tariff")
    until = "bis" if german else "to"
    return (
        f"{names[0] if german else names[1]} {day_label(item['start'], german)} {until} "
        f"{day_label(item['end'], german)}: {_number(item['price'], german)} ct/kWh"
    )


def component_label(item: dict[str, Any], german: bool) -> str:
    """Z. B. "Aufschlag Bezug 8,2 ct/kWh, 17:00–22:00, ab 01.01.2027"."""
    name_de, name_en, unit = _NAMES[item["type"]]
    if not german:
        unit = unit.replace("Monat", "month")
    parts = [f"{name_de if german else name_en} {_number(item['value'], german)} {unit}"]
    if item.get("time_from"):
        parts.append(f"{item['time_from'][:5]}–{item['time_to'][:5]}")
    if months := item.get("months"):
        names = _MONTHS_DE if german else _MONTHS_EN
        parts.append("/".join(names[m - 1][:3] for m in sorted(int(m) for m in months)))
    if item.get("month"):
        parts.append(month_label(item["month"], german))
    if item.get("start"):
        parts.append(f"{'ab' if german else 'from'} {day_label(item['start'], german)}")
    if item.get("end"):
        parts.append(f"{'bis' if german else 'to'} {day_label(item['end'], german)}")
    return ", ".join(parts)
