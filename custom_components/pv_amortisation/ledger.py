"""Stand der gespeicherten Energiewerte und Abgleich mit der Statistik (ohne HA).

Eigenverbrauch und Einspeisung je Stunde oder Viertelstunde sind die Grundlage der
Rechnung. Einmal gelesene Werte bleiben erhalten, auch wenn ein Zähler getauscht,
umbenannt oder die Datenbank von Home Assistant neu angelegt wird. Preise kommen
erst bei der Bewertung dazu.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from typing import Any, NamedTuple

from .calc import HourData, is_hour_key, is_number, is_timestamp

HOUR = 3600
QUARTER = 900


class EnergyRow(NamedTuple):
    ts: int
    seconds: int
    own: float
    export: float
    house: int  # 1: aus dem Hausverbrauch gerechnet

    def to_data(self) -> HourData:
        data = HourData(start=self.ts, seconds=self.seconds, grid_export=self.export)
        if self.house:
            data.house = self.own
        else:
            data.pv = self.own + self.export
        return data


@dataclass
class Changes:
    delete: list[int] = field(default_factory=list)
    rows: list[EnergyRow] = field(default_factory=list)
    kept_days: int = 0  # Tage, für die gerade Werte fehlen


@dataclass
class Ledger:
    until: float | None = None  # Ende der letzten gelesenen Stunde
    complete: bool = False  # Historie einmal vollständig gelesen
    # Tag -> Zählerart -> Zahl der Statistik-Zeilen, nur für die letzten Tage
    day_rows: dict[str, dict[str, int]] = field(default_factory=dict)
    # Zähler beim vollständigen Einlesen, um einen späteren Tausch zu erkennen
    meters: dict[str, list[str]] = field(default_factory=dict)
    # Tageswerte aus 0.5, für die es keine Statistik mehr gibt
    legacy_daily: dict[str, float] = field(default_factory=dict)

    def merge(
        self,
        block: Iterable[HourData],
        stored: Iterable[EnergyRow],
        day_of: Callable[[float], str],
        meters: set[str],
    ) -> Changes:
        """Gleicht einen Block ganzer Tage mit den gespeicherten Werten ab.

        Ein schon gelesener Tag wird nur ersetzt, wenn dafür keine Werte fehlen.
        Bei den letzten Tagen darf keine Zählerart weniger Statistik-Zeilen haben
        als beim letzten Mal. Bei älteren muss jeder Zähler aus dem Dashboard
        für alle gespeicherten Stunden Werte haben. Sonst bleibt der Tag stehen,
        und es kommen nur neue Stunden dazu.
        """
        changes = Changes()
        old_by_day: dict[str, dict[int, list[EnergyRow]]] = {}
        for row in stored:
            hour = row.ts - row.ts % HOUR
            old_by_day.setdefault(day_of(hour), {}).setdefault(hour, []).append(row)
        days: dict[str, list[HourData]] = {}
        for h in block:
            days.setdefault(day_of(h.start), []).append(h)
        until = self.until
        for day, hours in days.items():
            old = old_by_day.get(day, {})
            old_rows = self.day_rows.get(day)
            replaced = False
            known = until is not None and any(h.start < until for h in hours)
            if known:
                # Neue Stunden nicht mitzählen, sie verdecken sonst fehlende alte
                again = [h for h in hours if h.start < until]
                if old_rows is not None:
                    rows = _count_rows(again)
                    whole = all(rows.get(role, 0) >= n for role, n in old_rows.items())
                else:
                    whole = all(
                        sum(meter in h.meters for h in again) >= len(old) for meter in meters
                    )
                if whole:
                    if old_rows is not None:
                        present = {int(h.start) for h in hours}
                        for ts, entries in old.items():
                            if ts not in present:
                                changes.delete.extend(row.ts for row in entries)
                    old_rows, replaced = None, True
                else:
                    changes.kept_days += 1
                    hours = [h for h in hours if h.start >= until]
            for h in hours:
                self._write_hour(h, old.get(int(h.start), []), changes)
                self.until = max(self.until or 0, h.start + HOUR)
            total = dict(old_rows or {})
            for role, number in _count_rows(hours).items():
                total[role] = total.get(role, 0) + number
            if old_rows is not None or replaced or not known:
                self.day_rows[day] = total
        return changes

    @staticmethod
    def _write_hour(h: HourData, old: list[EnergyRow], changes: Changes) -> None:
        new = _to_rows(h)
        if new == old:
            return
        if len(old) > len(new) and old[0].house == new[0].house:
            # Feinere Werte gibt es nur einige Tage lang. Gespeicherte Viertelstunden
            # bleiben, solange die Stunde insgesamt noch stimmt.
            own, export = sum(r.own for r in old), sum(r.export for r in old)
            if abs(own - new[0].own) < 0.001 and abs(export - new[0].export) < 0.001:
                return
        changes.delete.extend(row.ts for row in old)
        changes.rows.extend(new)

    def forget_rows_before(self, day: str) -> None:
        self.day_rows = {d: rows for d, rows in self.day_rows.items() if d >= day}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, stored: Any) -> Ledger:
        """Gespeicherter Stand, ungültige Teile bleiben leer."""
        if not isinstance(stored, dict):
            return cls()
        day_rows = stored.get("day_rows")
        meters = stored.get("meters")
        legacy = stored.get("legacy_daily")
        until = stored.get("until")
        return cls(
            until=until if is_timestamp(until) else None,
            complete=stored.get("complete") is True,
            day_rows={
                day: rows
                for day, rows in (day_rows.items() if isinstance(day_rows, dict) else ())
                if isinstance(rows, dict) and all(is_number(n) for n in rows.values())
            },
            meters=meters if isinstance(meters, dict) else {},
            legacy_daily={
                day: value
                for day, value in (legacy.items() if isinstance(legacy, dict) else ())
                if is_number(value)
            },
        )


def rows_from_json(stored: Any) -> list[EnergyRow]:
    """Stundenwerte aus der Datei von 0.6 und 0.7, ohne ungültige Einträge."""
    hours = stored.get("hours") if isinstance(stored, dict) else None
    if not isinstance(hours, dict):
        return []
    return [
        EnergyRow(int(key), HOUR, float(values[0]), float(values[1]), int(bool(values[2])))
        for key, values in hours.items()
        if is_hour_key(key)
        and is_timestamp(int(key))
        and isinstance(values, list)
        and len(values) == 3
        and all(is_number(v) for v in values)
    ]


def _to_rows(h: HourData) -> list[EnergyRow]:
    own, how = h.self_consumption_checked()
    ts, house = int(h.start), int(how == "self_house")
    if h.quarters is None:
        return [EnergyRow(ts, HOUR, round(own, 4), round(h.grid_export, 4), house)]
    return [
        EnergyRow(ts + i * QUARTER, QUARTER, round(q_own, 5), round(q_export, 5), house)
        for i, (q_own, q_export) in enumerate(h.quarters)
    ]


def _count_rows(hours: list[HourData]) -> dict[str, int]:
    rows: dict[str, int] = {}
    for h in hours:
        for role, number in h.rows.items():
            rows[role] = rows.get(role, 0) + number
    return rows
