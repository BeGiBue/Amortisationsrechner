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
MAX_GAP = 24 * HOUR  # Abstand zweier Stunden, zwischen denen weniger als 24 fehlen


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
    # Stunde -> Zähler mit Statistik beim letzten Lesen, nur für die letzten Tage
    hour_meters: dict[int, list[str]] = field(default_factory=dict)
    # Zähler beim vollständigen Einlesen, um einen späteren Tausch zu erkennen
    meters: dict[str, list[str]] = field(default_factory=dict)
    # Tageswerte, für die es keine vollständigen Energiewerte mehr gibt
    legacy_daily: dict[str, float] = field(default_factory=dict)
    # Nach dem Verlust der Datenbank gehen sie bis zu diesem Tag den neu gelesenen
    # Energiewerten vor. None: Stand aus 0.5, nur für Tage vor der ersten Stunde.
    legacy_last: str | None = None
    legacy_open: bool = False  # noch nicht mit den neu gelesenen Werten verglichen

    def merge(
        self,
        block: Iterable[HourData],
        stored: Iterable[EnergyRow],
        day_of: Callable[[float], str],
        spans: dict[str, list[tuple[float, float]]] | None = None,
        first_stored: float | None = None,
        reread_all: bool = False,
    ) -> Changes:
        """Gleicht einen Block ganzer Tage mit den gespeicherten Werten ab.

        Ein schon gelesener Tag wird nur ersetzt, wenn dafür keine Werte fehlen.
        Bei den letzten Tagen ist je Stunde bekannt, welche Zähler Werte hatten.
        Bei älteren muss die Statistik jedes Zählers (`spans`: Teile ohne lange Lücke)
        vor dem Tag beginnen und bis zu seinem Ende reichen. Kurze Lücken stören
        nicht, ihre Energie steht in der nächsten Stunde.
        Bei „Neu berechnen“ (`reread_all`) genügt das auch für die letzten Tage, damit
        ein berichtigter Zähler überall gilt. Sonst bleibt der Tag stehen, und es kommen nur Stunden dazu, für die beim
        letzten Mal ein Zähler gefehlt hat.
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
            if old and until is not None:
                present = {int(h.start): h for h in hours}
                counted = all(ts in self.hour_meters for ts in old)
                whole = all(ts in present for ts in old) and (
                    (counted and all(self._has_all(present[ts]) for ts in old))
                    or (
                        (reread_all or not counted)
                        and _spanned(spans, min(old), max(old), first_stored)
                    )
                )
                if not whole:
                    changes.kept_days += 1
                    hours = [h for h in hours if h.start >= until or self._gains(h)]
            for h in hours:
                self._write_hour(h, old.get(int(h.start), []), changes)
                self.hour_meters[int(h.start)] = sorted(h.meters)
                self.until = max(self.until or 0, h.start + HOUR)
        return changes

    def _has_all(self, h: HourData) -> bool:
        """Alle Zähler vom letzten Mal haben in dieser Stunde wieder Werte."""
        return h.meters >= set(self.hour_meters[int(h.start)])

    def _gains(self, h: HourData) -> bool:
        """Nichts fehlt, und ein weiterer Zähler hat jetzt Werte."""
        known = self.hour_meters.get(int(h.start))
        return known is not None and h.meters > set(known)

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

    def forget_rows_before(self, start: float) -> None:
        self.hour_meters = {ts: m for ts, m in self.hour_meters.items() if ts >= start}

    def compare_legacy(self, daily: dict[str, float]) -> None:
        """Tageswerte verwerfen, die sich aus den Energiewerten genauso ergeben."""
        last = self.legacy_last
        assert last is not None
        self.legacy_daily = {
            day: value
            for day, value in self.legacy_daily.items()
            if abs(value - daily.get(day, 0.0)) > 0.01
            and (day < last or value > daily.get(day, 0.0))
        }
        self.legacy_open = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, stored: Any) -> Ledger:
        """Gespeicherter Stand, ungültige Teile bleiben leer."""
        if not isinstance(stored, dict):
            return cls()
        hour_meters = stored.get("hour_meters")
        last = stored.get("legacy_last")
        meters = stored.get("meters")
        legacy = stored.get("legacy_daily")
        until = stored.get("until")
        return cls(
            until=until if is_timestamp(until) else None,
            complete=stored.get("complete") is True,
            hour_meters={
                int(ts): known
                for ts, known in (hour_meters.items() if isinstance(hour_meters, dict) else ())
                if is_hour_key(ts)
                and isinstance(known, list)
                and all(isinstance(meter, str) for meter in known)
            },
            meters=meters if isinstance(meters, dict) else {},
            legacy_daily={
                day: value
                for day, value in (legacy.items() if isinstance(legacy, dict) else ())
                if is_number(value)
            },
            legacy_last=last if isinstance(last, str) else None,
            legacy_open=isinstance(last, str) and stored.get("legacy_open") is True,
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


def _spanned(
    spans: dict[str, list[tuple[float, float]]] | None,
    begin: float,
    end: float,
    first_stored: float | None,
) -> bool:
    """Reicht die Statistik jedes Zählers ohne lange Lücke von `begin` bis `end`?

    Die erste Stunde eines Zählers enthält nur einen Teil der Energie, die erste nach
    einer Lücke zu viel. Sie genügt deshalb nur, wenn auch die gespeicherten Werte
    dort beginnen.
    """
    return bool(spans) and all(
        any(
            (first < begin or first == begin == first_stored) and last >= end
            for first, last in parts
        )
        for parts in spans.values()
    )


def add_to_span(parts: list[tuple[float, float]], ts: float) -> None:
    """Nächste Statistik-Stunde eines Zählers. Nach 24 fehlenden beginnt ein neuer Teil."""
    if parts and ts - parts[-1][1] <= MAX_GAP:
        parts[-1] = (parts[-1][0], ts)
    else:
        parts.append((ts, ts))
