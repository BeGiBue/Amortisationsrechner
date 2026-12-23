"""Gespeicherter Eigenverbrauch und Einspeisung je Stunde (ohne Home Assistant).

Grundlage der Rechnung. Eine einmal gelesene Stunde bleibt erhalten, auch wenn
ein Zähler getauscht, umbenannt oder die Datenbank von Home Assistant neu
angelegt wird. Preise kommen erst bei der Bewertung dazu.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from .calc import HourData, is_hour_key, is_number, is_timestamp

HOUR = 3600


@dataclass
class Ledger:
    # Stundenbeginn -> [Eigenverbrauch kWh, Einspeisung kWh, 1 = mit Hausverbrauch]
    hours: dict[int, list[Any]] = field(default_factory=dict)
    until: float | None = None  # Ende der letzten gelesenen Stunde
    complete: bool = False  # Historie einmal vollständig gelesen
    # Tag -> Zählerart -> Zahl der Statistik-Zeilen, nur für die letzten Tage
    day_rows: dict[str, dict[str, int]] = field(default_factory=dict)
    # Zähler beim vollständigen Einlesen, um einen späteren Tausch zu erkennen
    meters: dict[str, list[str]] = field(default_factory=dict)
    # Zähler beim letzten Einlesen
    last_meters: dict[str, list[str]] = field(default_factory=dict)
    # Tageswerte aus 0.5, für die es keine Statistik mehr gibt
    legacy_daily: dict[str, float] = field(default_factory=dict)

    def merge(self, block: Iterable[HourData], day_of: Callable[[float], str]) -> None:
        """Übernimmt einen Block, der nur ganze Tage und neue Stunden enthält.

        Ein schon gelesener Tag wird nur ersetzt, wenn keine Zählerart weniger
        Statistik-Zeilen hat als beim letzten Mal. Sonst fehlen gerade Werte, und
        es kommen nur die neuen Stunden dazu.
        """
        days: dict[str, list[HourData]] = {}
        for hour in block:
            days.setdefault(day_of(hour.start), []).append(hour)
        until = self.until
        for day, hours in days.items():
            old_rows = self.day_rows.get(day)
            replaced = False
            known = until is not None and any(h.start < until for h in hours)
            if known:
                # Neue Stunden nicht mitzählen, sie verdecken sonst fehlende alte
                rows = _count_rows([h for h in hours if h.start < until])
                if old_rows is not None and all(
                    rows.get(role, 0) >= number for role, number in old_rows.items()
                ):
                    self._remove_day(day, hours[0].start, day_of)
                    old_rows, replaced = None, True
                else:
                    hours = [h for h in hours if h.start >= until]
            for h in hours:
                own, how = h.self_consumption_checked()
                self.hours[int(h.start)] = [
                    round(own, 4), round(h.grid_export, 4), int(how == "self_house")
                ]
                self.until = max(self.until or 0, h.start + HOUR)
            total = dict(old_rows or {})
            for role, number in _count_rows(hours).items():
                total[role] = total.get(role, 0) + number
            if old_rows is not None or replaced or not known:
                self.day_rows[day] = total

    def _remove_day(self, day: str, around: float, day_of: Callable[[float], str]) -> None:
        first = int(around) - 26 * HOUR
        for ts in range(first, first + 53 * HOUR, HOUR):
            if ts in self.hours and day_of(ts) == day:
                del self.hours[ts]

    def forget_rows_before(self, day: str) -> None:
        self.day_rows = {d: rows for d, rows in self.day_rows.items() if d >= day}

    def select(self, start: float) -> list[HourData]:
        """Stunden ab `start` in zeitlicher Reihenfolge."""
        return [_to_hour(ts, self.hours[ts]) for ts in sorted(t for t in self.hours if t >= start)]

    def to_dict(self) -> dict[str, Any]:
        return {
            "hours": {str(ts): values for ts, values in self.hours.items()},
            "until": self.until,
            "complete": self.complete,
            "day_rows": self.day_rows,
            "meters": self.meters,
            "last_meters": self.last_meters,
            "legacy_daily": self.legacy_daily,
        }

    @classmethod
    def from_dict(cls, stored: Any) -> tuple[Ledger, int]:
        """Gespeicherte Stunden ohne ungültige Einträge und die Zahl der verworfenen."""
        if not isinstance(stored, dict) or not isinstance(stored.get("hours"), dict):
            return cls(), 1
        hours = {
            int(key): values
            for key, values in stored["hours"].items()
            if is_hour_key(key)
            and isinstance(values, list)
            and len(values) == 3
            and all(is_number(v) for v in values)
        }
        dropped = len(stored["hours"]) - len(hours)
        if not hours:
            return cls(), dropped
        until = max(hours) + HOUR
        if not is_timestamp(until):
            return cls(), dropped + 1
        day_rows = stored.get("day_rows")
        meters = stored.get("meters")
        last_meters = stored.get("last_meters")
        legacy = stored.get("legacy_daily")
        return cls(
            hours=hours,
            until=until,
            complete=stored.get("complete") is True,
            day_rows={
                day: rows
                for day, rows in (day_rows.items() if isinstance(day_rows, dict) else ())
                if isinstance(rows, dict) and all(is_number(n) for n in rows.values())
            },
            meters=meters if isinstance(meters, dict) else {},
            last_meters=last_meters if isinstance(last_meters, dict) else {},
            legacy_daily={
                day: value
                for day, value in (legacy.items() if isinstance(legacy, dict) else ())
                if is_number(value)
            },
        ), dropped


def _count_rows(hours: list[HourData]) -> dict[str, int]:
    rows: dict[str, int] = {}
    for h in hours:
        for role, number in h.rows.items():
            rows[role] = rows.get(role, 0) + number
    return rows


def _to_hour(ts: int, values: list[Any]) -> HourData:
    own, export, by_house = values
    if by_house:
        return HourData(start=ts, house=own, grid_export=export)
    return HourData(start=ts, pv=own + export, grid_export=export)
