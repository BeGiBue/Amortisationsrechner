"""Eigene Datenbankdatei für Energiewerte und gemerkte Preise.

Alte Werte liegen nur auf der Festplatte und werden abschnittsweise geladen. Jeder
Lauf schreibt nur, was sich geändert hat, und zwar ganz oder gar nicht. Ein Absturz
hinterlässt deshalb keinen halben Stand. Alle Methoden laufen im Executor.
"""

from __future__ import annotations

from collections.abc import Iterable
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any

from .ledger import EnergyRow

SCHEMA = """
CREATE TABLE IF NOT EXISTS energy (
    ts INTEGER PRIMARY KEY,      -- Beginn (UTC-Sekunden)
    seconds INTEGER NOT NULL,    -- 3600 oder 900
    own REAL NOT NULL,           -- Eigenverbrauch kWh
    export REAL NOT NULL,        -- Einspeisung kWh
    house INTEGER NOT NULL       -- 1: aus dem Hausverbrauch gerechnet
);
CREATE TABLE IF NOT EXISTS entity (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS price (
    entity INTEGER NOT NULL, ts INTEGER NOT NULL, price REAL NOT NULL,  -- €/kWh
    PRIMARY KEY (entity, ts)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class DatabaseClosed(Exception):
    """Die Integration wurde entladen, es darf nichts mehr geschrieben werden."""


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._con: sqlite3.Connection | None = None

    def open(self) -> bool:
        """Öffnet die Datei. False: Sie war beschädigt und wurde beiseitegelegt."""
        with self._lock:
            try:
                self._connect()
                assert self._con is not None
                if self._con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise sqlite3.DatabaseError("quick_check")
                return True
            except sqlite3.OperationalError:
                raise  # z. B. Platte voll oder keine Rechte: Datei nicht anrühren
            except sqlite3.DatabaseError:
                if self._con is not None:
                    self._con.close()
                self.path.replace(self.path.with_suffix(".damaged"))
                self.path.with_name(self.path.name + "-journal").unlink(missing_ok=True)
                self._connect()
                return False

    def _connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(self.path, check_same_thread=False)
        self._con.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            if self._con is not None:
                self._con.close()
                self._con = None

    def remove(self) -> None:
        self.close()
        for path in (
            self.path,
            self.path.with_name(self.path.name + "-journal"),
            self.path.with_suffix(".damaged"),
        ):
            path.unlink(missing_ok=True)

    @property
    def _open(self) -> sqlite3.Connection:
        if self._con is None:
            raise DatabaseClosed
        return self._con

    # ------------------------------------------------------------------ Lesen

    def meta(self, key: str) -> Any:
        with self._lock:
            row = self._open.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def energy(self, start: float, end: float) -> list[EnergyRow]:
        with self._lock:
            return [
                EnergyRow(*row)
                for row in self._open.execute(
                    "SELECT ts, seconds, own, export, house FROM energy"
                    " WHERE ts >= ? AND ts < ? ORDER BY ts",
                    (start, end),
                )
            ]

    def energy_range(self) -> tuple[int, int] | None:
        """Beginn der ersten und Ende der letzten gespeicherten Zeile."""
        with self._lock:
            first = self._open.execute("SELECT MIN(ts) FROM energy").fetchone()[0]
            if first is None:
                return None
            last = self._open.execute(
                "SELECT ts + seconds FROM energy ORDER BY ts DESC LIMIT 1"
            ).fetchone()[0]
        return first, last

    def prices(self, entity: str, start: float, end: float) -> tuple[dict[int, float], float | None]:
        """Gemerkte Preise im Bereich und der letzte davor."""
        with self._lock:
            row = self._open.execute("SELECT id FROM entity WHERE name = ?", (entity,)).fetchone()
            if row is None:
                return {}, None
            found = dict(
                self._open.execute(
                    "SELECT ts, price FROM price WHERE entity = ? AND ts >= ? AND ts < ?",
                    (row[0], start, end),
                )
            )
            before = self._open.execute(
                "SELECT price FROM price WHERE entity = ? AND ts < ? ORDER BY ts DESC LIMIT 1",
                (row[0], start),
            ).fetchone()
        return found, before[0] if before else None

    def price_hours(self) -> dict[str, int]:
        """Entität -> Zahl der Stunden mit gemerktem Preis."""
        with self._lock:
            return dict(
                self._open.execute(
                    "SELECT name, COUNT(DISTINCT ts / 3600) FROM price"
                    " JOIN entity ON entity.id = price.entity GROUP BY name"
                )
            )

    # --------------------------------------------------------------- Schreiben

    def write(
        self,
        *,
        delete: Iterable[int] = (),
        rows: Iterable[EnergyRow] = (),
        prices: dict[str, dict[int, float]] | None = None,
        meta: dict[str, Any] | None = None,
        only_missing: bool = False,
    ) -> None:
        """Schreibt alles in einem Schritt, ganz oder gar nicht.

        `only_missing`: Vorhandene Energiewerte und Preise bleiben unverändert.
        """
        insert = "INSERT OR IGNORE" if only_missing else "INSERT OR REPLACE"
        with self._lock, self._open as con:
            con.executemany("DELETE FROM energy WHERE ts = ?", ((ts,) for ts in delete))
            con.executemany(f"{insert} INTO energy VALUES (?, ?, ?, ?, ?)", rows)
            for entity, values in (prices or {}).items():
                con.execute("INSERT OR IGNORE INTO entity (name) VALUES (?)", (entity,))
                number = con.execute(
                    "SELECT id FROM entity WHERE name = ?", (entity,)
                ).fetchone()[0]
                con.executemany(
                    f"{insert} INTO price VALUES (?, ?, ?)",
                    ((number, ts, price) for ts, price in values.items()),
                )
            con.executemany(
                "INSERT OR REPLACE INTO meta VALUES (?, ?)",
                ((key, json.dumps(value)) for key, value in (meta or {}).items()),
            )
