"""Koordinator: liest Statistiken stündlich und rechnet die Ersparnis fort."""

from __future__ import annotations

from array import array
import asyncio
from bisect import bisect_right, insort
from dataclasses import replace
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.components.recorder.statistics import (
    get_metadata,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfEnergy
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .calc import (
    HourData,
    PriceSettings,
    PriceState,
    Summary,
    clean_hours,
    clean_steps,
    convert_price,
    final_prices,
    corrected_price,
    hour_savings,
    is_entity,
    is_number,
    is_timestamp,
    is_valid_state,
    parse_number,
    resolve_entity_price,
    set_step,
    silent_meters,
    step_value,
    summarize,
    update_entity_steps,
)
from .const import (
    CHUNK_DAYS,
    CONF_COMMISSIONING_DATE,
    CONF_INVESTMENT,
    CONF_PRICE_COMPONENTS,
    CONF_PRICE_CORRECTIONS,
    CONF_PRICE_EXPORT,
    CONF_PRICE_EXPORT_ENTITY,
    CONF_PRICE_EXPORT_FROM,
    CONF_PRICE_FROM,
    CONF_FEED_IN_FROM,
    CONF_FINAL_PRICE_ENTITIES,
    CONF_PRICE_IMPORT,
    CONF_PRICE_IMPORT_ENTITY,
    CONF_START_SAVINGS,
    DOMAIN,
    FINE_DAYS,
    HIGH_PRICE,
    LOGGER,
    GRID_START_TOLERANCE,
    REPRICE_KEYS,
    REWIND_DAYS,
    STATS_DELAY_MINUTES,
    STORAGE_VERSION,
)
from . import hints, savings_statistics
from .components import PriceComponents
from .energy_source import EnergyStats, async_get_energy_stats
from .database import Database, DatabaseClosed
from .ledger import (
    HOUR,
    MAX_GAP,
    QUARTER,
    EnergyRow,
    Ledger,
    add_to_span,
    rows_from_json,
)

# Preisart -> (Festpreis, Preis-Entität, deren Beginn) in den Einstellungen
PRICE_KINDS = {
    "import": (CONF_PRICE_IMPORT, CONF_PRICE_IMPORT_ENTITY, CONF_PRICE_FROM),
    "export": (CONF_PRICE_EXPORT, CONF_PRICE_EXPORT_ENTITY, CONF_PRICE_EXPORT_FROM),
}


def database_path(hass: HomeAssistant, entry_id: str) -> Path:
    return Path(hass.config.path(".storage", f"{DOMAIN}.{entry_id}.db"))


def _ts(value: Any) -> float:
    """Statistik-Zeitstempel (float oder datetime) -> UTC-Timestamp."""
    if isinstance(value, datetime):
        return value.timestamp()
    return float(value)


def _local_midnight_ts(value: str | None) -> float | None:
    if not value:
        return None
    return dt_util.start_of_local_day(date.fromisoformat(value)).timestamp()


def _floor_hour(ts: float) -> float:
    return ts - (ts % HOUR)


def _ceil_hour(ts: float) -> float:
    return -_floor_hour(-ts)


def _local_time(ts: float) -> datetime:
    return dt_util.as_local(dt_util.utc_from_timestamp(ts))


def _day(ts: float) -> str:
    return _local_time(ts).date().isoformat()


def _day_start(day: date) -> float:
    """Erste volle Stunde eines Ortstags."""
    return _ceil_hour(dt_util.start_of_local_day(day).timestamp())


def _state_price(state: State, fallback_unit: str | None) -> float | None:
    """Preis eines Zustands in €/kWh, umgerechnet mit seiner eigenen Einheit."""
    value = parse_number(state.state)
    if value is None:
        return None
    return convert_price(value, state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) or fallback_unit)


def _load_price_steps(
    hass: HomeAssistant,
    entity_id: str,
    start_ts: float,
    end_ts: float,
    fallback_unit: Any,
    current: tuple[float, Any] | None = None,
) -> tuple[list[float], list[float]]:
    """Liest den Verlauf einer Preis-Entität (läuft im Recorder-Thread).

    Auch reine Attributänderungen: Eine berichtigte Einheit gilt ab ihrer Stunde.
    Fehlt die Einheit (zeitweise oder weil HA Attribute über 16 KB nicht
    speichert), gilt die letzte bekannte, sonst `fallback_unit`. `current` ist
    Zeitpunkt und Einheit des aktuellen Zustands, der seine Attribute noch hat.
    """
    states = get_significant_states(
        hass,
        dt_util.utc_from_timestamp(start_ts),
        dt_util.utc_from_timestamp(end_ts),
        [entity_id],
        include_start_time_state=True,
        significant_changes_only=False,
    ).get(entity_id, [])
    states.reverse()
    times: list[float] = []
    prices: list[float] = []
    unit = fallback_unit
    while states:
        state = states.pop()  # verbrauchte Einträge samt Attributen freigeben
        if (number := parse_number(state.state)) is None:
            continue  # unavailable, unknown, nan
        updated = state.last_updated.timestamp()
        unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) or (
            current[1] if current and current[1] and updated >= current[0] else unit
        )
        price = convert_price(number, unit)
        if not prices or prices[-1] != price:
            times.append(updated)
            prices.append(price)
    return times, prices


def _continue_steps(
    known: dict[str, list[list[Any]]], newer: dict[str, list[list[Any]]], left: float
) -> dict[str, list[list[Any]]]:
    """Zeitachsen um die Änderungen ergänzen, die eine ältere Version seitdem kennt."""
    result = {}
    for kind, steps in known.items():
        for ts, value in newer[kind]:
            if ts >= max(left, steps[-1][0] if steps else 0) and (
                not steps or steps[-1][1] != value
            ):
                steps = set_step(steps, ts, value)
        result[kind] = steps
    return result


def _series(rows: list[dict[str, Any]], key: str) -> dict[float, float]:
    """Statistik-Zeilen als Stundenbeginn -> Wert, ohne ungültige Zahlen."""
    return {
        _ts(row["start"]): value
        for row in rows
        if (value := parse_number(row.get(key))) is not None
    }


def _quarter_means(values: dict[float, float]) -> dict[float, float]:
    """5-Minuten-Mittel -> Mittel je Viertelstunde."""
    groups: dict[float, list[float]] = {}
    for ts, value in values.items():
        groups.setdefault(ts - ts % QUARTER, []).append(value)
    return {ts: sum(group) / len(group) for ts, group in groups.items()}


def _value_at(steps: tuple[list[float], list[float]], ts: float) -> float | None:
    """Wert einer Treppenfunktion zum Zeitpunkt ts (None vor dem ersten Wert)."""
    times, values = steps
    i = bisect_right(times, ts)
    return values[i - 1] if i else None


class PVAmortisationCoordinator(DataUpdateCoordinator[Summary]):
    """Hält den Rechenstand und aktualisiert ihn stündlich."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            LOGGER,
            name=DOMAIN,
            update_interval=timedelta(minutes=30),
            config_entry=entry,
        )
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        # Energiewerte und gemerkte Preise liegen auf der Festplatte
        self._db = Database(database_path(hass, entry.entry_id))
        self._ledger = Ledger()
        self._first_ts: int | None = None  # erste gespeicherte Stunde
        self._price_hours: dict[str, int] = {}
        self._reread_all = False  # "Neu berechnen" gedrückt
        # Ab wann welcher Festpreis und welche Entität gilt, letzte bekannte Einheiten
        self._fixed_steps: dict[str, list[list[Any]]] = {"import": [], "export": []}
        self._entity_steps: dict[str, list[list[Any]]] = {"import": [], "export": []}
        self._units: dict[str, str] = {}
        self._known_price_from: dict[str, str | None] = {}
        self._created = dt_util.utcnow().timestamp()
        self._closed = False
        self._lock = asyncio.Lock()
        self._state: dict[str, Any] | None = None

    # ------------------------------------------------------------------ Konfig

    @property
    def conf(self) -> dict[str, Any]:
        return {**self.config_entry.data, **self.config_entry.options}

    def _signature(self) -> str:
        """Kennung aller Vorgaben, die auch vergangene Stunden bewerten."""
        relevant = {k: self.conf.get(k) or None for k in REPRICE_KEYS}
        relevant["fixed"] = self._fixed_steps
        relevant["entities"] = self._entity_steps
        relevant["time_zone"] = str(dt_util.get_default_time_zone())
        return hashlib.sha1(json.dumps(relevant, sort_keys=True).encode()).hexdigest()

    @property
    def ready(self) -> bool:
        """True, sobald die Historie einmal komplett berechnet wurde."""
        return bool(self._state and self._state.get("complete"))

    async def async_initialize(self) -> None:
        """Gespeicherten Stand laden, ohne zu rechnen (schneller Setup)."""
        async with self._lock:
            await self._async_load()
            try:
                await self._async_open_database()
            except (OSError, sqlite3.Error) as err:
                await self._async_db(self._db.close)
                raise ConfigEntryNotReady(
                    f"Datenbank mit den Energiewerten lässt sich nicht nutzen: {err}"
                ) from err
        self.async_set_updated_data(self._summary())

    async def _async_open_database(self) -> None:
        if not await self._async_db(self._db.open):
            LOGGER.warning(
                "Datenbank mit den Energiewerten war beschädigt und wurde beiseitegelegt, "
                "die Werte werden neu gelesen"
            )
        ledger = await self._async_db(self._db.meta, "ledger")
        if ledger is None:
            await self._async_import_old_files()
        else:
            self._ledger = Ledger.from_dict(ledger)
            self._load_price_settings(await self._async_db(self._db.meta, "prices"))
            if self._other_version_ran():
                await self._async_import_newer_files()
        await self._async_load_range()
        if self._sync_price_settings():
            await self._async_db_write(meta={"prices": self._price_settings()})

    async def _async_old_file(self, suffix: str) -> Any:
        key = f"{DOMAIN}.{self.config_entry.entry_id}.{suffix}"
        return await Store(self.hass, STORAGE_VERSION, key).async_load()

    async def _async_import_old_files(self) -> None:
        """Leere Datenbank: Dateien bis 0.7 und die Tageswerte übernehmen.

        Die Dateien bleiben liegen, falls man zurückgeht.
        """
        assert self._state is not None
        energy = await self._async_old_file("energy")
        rows = rows_from_json(energy)
        self._ledger = Ledger.from_dict(energy) if rows else Ledger()
        until = max(row.ts for row in rows) + HOUR if rows else 0
        valued = self._state.get("valued_until")
        if valued is None or valued > until:
            # Nach dem Update von 0.5 oder dem Verlust der Datenbank: Tageswerte
            # behalten, für die Energiewerte fehlen (ohne die Gebühr, sie wird beim
            # Bewerten erneut abgezogen)
            fees = self._state.get("fees", {})
            self._ledger.legacy_daily |= {
                day: value + fees.get(day, 0.0) for day, value in self._state["daily"].items()
            }
            if valued is not None:
                self._ledger.legacy_last = _day(valued - HOUR)
                self._ledger.legacy_open = True
        stored = await self._async_old_file("prices")
        prices = self._load_prices(stored) if isinstance(stored, dict) else {}
        self._state["signature"] = ""  # alles neu bewerten und Preise merken
        self._state["statistics"] = None  # und die Statistik vollständig schreiben
        await self._async_db_write(
            rows=rows,
            prices=prices,
            meta={"ledger": self._ledger.to_dict(), "prices": self._price_settings()},
        )

    def _other_version_ran(self) -> bool:
        """Hat seit dem letzten Lauf 0.6 oder 0.7 gerechnet?"""
        assert self._state is not None
        stand = self._state.get("stand")
        signature = self._state["signature"]
        return stand is not None and (
            stand[1] != self._state.get("valued_until")
            or (signature != "" and signature != stand[0])
        )

    async def _async_import_newer_files(self) -> None:
        """Nach der Rückkehr von einer älteren Version: ergänzen, was sie gelesen hat."""
        assert self._state is not None
        left = self._state["stand"][1]
        fixed, entities = self._fixed_steps, self._entity_steps
        units, price_from = self._units, self._known_price_from
        rows = rows_from_json(await self._async_old_file("energy"))
        stored = await self._async_old_file("prices")
        prices: dict[str, dict[int, float]] = {}
        if isinstance(stored, dict):
            self._fixed_steps = {kind: [] for kind in PRICE_KINDS}
            self._entity_steps = {kind: [] for kind in PRICE_KINDS}
            prices = self._load_prices(stored)
            self._fixed_steps = _continue_steps(fixed, self._fixed_steps, left)
            self._entity_steps = _continue_steps(entities, self._entity_steps, left)
            self._units = {**units, **self._units}
            self._known_price_from = price_from
        self._state["signature"] = ""
        self._state["statistics"] = None  # die alte Version schreibt sie nicht fort
        await self._async_db_write(
            rows=rows, prices=prices, meta={"prices": self._price_settings()}, only_missing=True
        )
        # Erst danach merken, sonst fehlen die Werte nach einem Fehler
        self._state["stand"] = ["", self._state.get("valued_until")]
        await self._async_save_state()

    async def _async_db(self, function, *args: Any) -> Any:
        return await self.hass.async_add_executor_job(function, *args)

    async def _async_db_write(self, **values: Any) -> None:
        await self.hass.async_add_executor_job(lambda: self._db.write(**values))

    async def _async_load_range(self) -> None:
        """Umfang der gespeicherten Werte. Er gilt, falls der Stand dazu nicht passt."""
        found = await self._async_db(self._db.energy_range)
        self._first_ts = found[0] if found else None
        self._ledger.until = found[1] if found else None
        if found is None:
            self._ledger.complete = False
        self._price_hours = await self._async_db(self._db.price_hours)

    async def async_close(self) -> None:
        """Beim Entladen: Danach darf eine noch laufende Berechnung nichts mehr schreiben."""
        self._closed = True
        await self._async_db(self._db.close)

    # --------------------------------------------------------------- Preise

    def _load_prices(self, stored: dict[str, Any]) -> dict[str, dict[int, float]]:
        """Preisdatei bis 0.7: Einstellungen übernehmen, gemerkte Preise zurückgeben."""
        self._load_price_settings(stored)
        dropped = 0
        prices: dict[str, dict[int, float]] = {}
        other = stored.get("other")
        sources = list(other.items()) if isinstance(other, dict) else []
        # "import"/"export" gehören zur zuletzt gewählten Entität
        for kind, (_, entity_key, _) in PRICE_KINDS.items():
            steps = self._entity_steps[kind]
            entity = steps[-1][1] if steps else self.conf.get(entity_key)
            if entity:
                sources.append((entity, stored.get(kind, {})))
        for entity, entries in sources:
            hours, invalid = clean_hours(entries)
            dropped += invalid
            prices.setdefault(entity, {}).update({int(k): v for k, v in hours.items()})
        if dropped:
            LOGGER.warning(
                "Preisdatei enthielt %s ungültige Einträge, sie werden ignoriert", dropped
            )
        return prices

    def _load_price_settings(self, stored: Any) -> None:
        if not isinstance(stored, dict):
            return
        for target, key, valid in (
            (self._fixed_steps, "fixed", is_number),
            (self._entity_steps, "entities", is_entity),
        ):
            source = stored.get(key)
            for kind in PRICE_KINDS:
                target[kind], invalid = clean_steps(
                    source.get(kind) if isinstance(source, dict) else None, valid
                )
                if invalid:
                    LOGGER.warning("Ungültige Preis-Einstellungen (%s) werden ignoriert", key)
        if isinstance(units := stored.get("units"), dict):
            self._units = {k: v for k, v in units.items() if isinstance(v, str)}
        # Bis 0.7 galt ein gemeinsames Datum
        known = stored.get("price_from")
        self._known_price_from = (
            known if isinstance(known, dict) else {kind: known for kind in PRICE_KINDS}
        )

    def _price_settings(self) -> dict[str, Any]:
        return {
            "fixed": self._fixed_steps,
            "entities": self._entity_steps,
            "units": self._units,
            "price_from": self._known_price_from,
        }

    async def _async_save_state(self) -> None:
        if not self._closed:
            assert self._state is not None
            await self._store.async_save(self._state)

    def _sync_price_settings(self) -> bool:
        """Übernimmt geänderte Festpreise und Preis-Entitäten in ihre Zeitachsen.

        Sie gelten ab der laufenden Stunde, ältere Stunden behalten ihren Preis.
        """
        now_hour = _floor_hour(dt_util.utcnow().timestamp())
        changed = False
        for kind, (fixed_key, entity_key, from_key) in PRICE_KINDS.items():
            # Eingabe in ct/kWh, gerechnet wird in €/kWh
            fixed = round(float(self.conf.get(fixed_key) or 0) / 100, 6)
            steps = self._fixed_steps[kind]
            if not steps or steps[-1][1] != fixed:
                self._fixed_steps[kind] = set_step(steps, now_hour if steps else 0, fixed)
                changed = True

            old = self._entity_steps[kind]
            price_from = self.conf.get(from_key) or None
            from_changed = price_from != self._known_price_from.get(kind)
            start = _local_midnight_ts(price_from)
            if start is None and not old:
                # Leer: ab Installation, bei einer später gewählten Entität ab jetzt
                assert self._state is not None
                start = self._state["installed_at"]
            new = update_entity_steps(
                old, self.conf.get(entity_key) or None, now_hour, start, from_changed
            )
            if new != old or from_changed:
                self._entity_steps[kind], changed = new, True
                self._known_price_from[kind] = price_from
        return changed

    def last_price(self, kind: str) -> dict[str, Any] | None:
        """Preis der letzten gerechneten Stunde (ct/kWh), Stunde und Herkunft."""
        last = (self._state or {}).get("last_prices")
        if not last:
            return None
        return {
            "price": round(last[kind] * 100, 3),
            "stunde": _local_time(last["start"]).isoformat(),
            "quelle": last.get(f"{kind}_source"),
        }

    def entities_ever_used(self, kind: str) -> list[str]:
        """Alle Entitäten, die für diese Preisart je gewählt waren, die neueste zuerst."""
        return list(dict.fromkeys(e for _, e in reversed(self._entity_steps[kind]) if e))

    @property
    def own_prices_from(self) -> float | None:
        """Beginn der aktuell gewählten Preis-Entitäten (der frühere)."""
        starts = [steps[-1][0] for steps in self._entity_steps.values() if steps and steps[-1][1]]
        return min(starts) if starts else None

    @property
    def diagnostics(self) -> dict[str, Any]:
        until, own = self._ledger.until, self.own_prices_from
        return {
            "berechnet_bis": _local_time(until).isoformat() if until else None,
            "eigene_preise_ab": _local_time(own).isoformat() if own else None,
            "preisquellen_stunden": self._source_counts(),
            "gemerkte_preise_stunden": {
                kind: sum(
                    self._price_hours.get(e, 0) for e in {step[1] for step in steps if step[1]}
                )
                for kind, steps in self._entity_steps.items()
            },
            "berechnung_laeuft": not self.ready or self._reread_all,
        }

    def _source_counts(self) -> dict[str, int]:
        st = self._state or {}
        total = dict(st.get("source_counts", {}))
        for counts in st.get("day_counts", {}).values():
            for key, number in counts.items():
                total[key] = total.get(key, 0) + number
        # Viertelstunden zählen anteilig
        return {k: int(v) if v == int(v) else round(v, 2) for k, v in total.items()}

    # --------------------------------------------------------------- Zustand

    def _fresh_state(self, installed_at: float | None = None) -> dict[str, Any]:
        return {
            "installed_at": installed_at or dt_util.utcnow().timestamp(),
            "signature": "",
            "complete": False,
            "daily": {},
            "source_counts": {},
            # Zählung der letzten Tage, damit sie ersetzt werden können
            "day_counts": {},
            "high_prices": {},
        }

    async def _async_load(self) -> None:
        stored = await self._store.async_load()
        if is_valid_state(stored):
            self._state = stored
            return
        installed_at = None
        if stored:
            LOGGER.warning("Gespeicherter Rechenstand ist beschädigt, rechne komplett neu")
            if isinstance(stored, dict) and is_timestamp(stored.get("installed_at")):
                installed_at = stored["installed_at"]
        self._state = self._fresh_state(installed_at)
        await self._async_save_state()

    # ----------------------------------------------------------------- Update

    async def _async_update_data(self) -> Summary:
        async with self._lock:
            if self._state is None:
                await self._async_load()
            assert self._state is not None
            try:
                await self._async_process()
            except UpdateFailed:
                raise
            except DatabaseClosed:
                return self._summary()  # Integration wurde gerade entladen
            except Exception as err:  # noqa: BLE001
                await self._async_save_state()  # merkt sich, was noch zu bewerten ist
                raise UpdateFailed(f"Berechnung fehlgeschlagen: {err}") from err
            await self._async_save_state()
            return self._summary()

    async def async_recalculate(self) -> None:
        """Alle Stunden neu aus der Statistik lesen und bewerten (Button).

        Tage, für die Zählerwerte fehlen, behalten ihren gespeicherten Stand.
        """
        async with self._lock:
            assert self._state is not None
            self._reread_all = True
            self._state["signature"] = ""  # danach alles neu bewerten
            self._state.pop("firsts", None)  # Statistik kann jetzt früher beginnen
            await self._async_save_state()
        await self.async_refresh()

    def _summary(self) -> Summary:
        assert self._state is not None
        return summarize(
            self._state["daily"],
            float(self.conf.get(CONF_START_SAVINGS) or 0),
            float(self.conf.get(CONF_INVESTMENT) or 0),
            dt_util.now().date(),
        )

    # ------------------------------------------------------------- Rechnung

    async def _async_process(self) -> None:
        assert self._state is not None
        stats = await async_get_energy_stats(self.hass)
        if not stats.solar:
            raise UpdateFailed("Im Energie-Dashboard ist keine PV-Anlage eingetragen")

        end = _floor_hour(
            (dt_util.utcnow() - timedelta(minutes=STATS_DELAY_MINUTES)).timestamp()
        )
        await self._async_check_meters(stats)
        first_day = await self._async_read_energy(stats, end)
        if self._closed or not self._ledger.complete or self._first_ts is None:
            return
        # Noch zu bewerten: neue Tage und was nach einem Fehler offen blieb
        until, valued = self._ledger.until, self._state.get("valued_until")
        days = [first_day] if first_day else []
        if open_from := self._state.get("value_from"):
            days.append(date.fromisoformat(open_from))
        if valued is not None and valued != until:
            days.append(self._reread_day(min(valued, until)))
        everything = (
            valued is None
            or not self.ready
            or self._state.get("statistics") is None  # noch nie fertig geschrieben
            or self._state["signature"] != self._signature()
            # Die Zählung der Preisquellen gibt es nur für die letzten Tage einzeln
            or (days and min(days) < self._reread_day(valued))
        )
        if days and not everything:
            everything = not await self._async_statistics_intact()
        if everything or days:
            self._state["value_from"] = min(days).isoformat() if days else None
            await self._async_value_hours(None if everything else min(days))
        if self._closed:
            return
        self._state["complete"] = True
        await self._async_check_starts(stats)
        self._show_high_prices()

    async def _async_read_energy(self, stats: EnergyStats, end: float) -> date | None:
        """Liest neue Stunden aus der Statistik in die gespeicherten Stundenwerte.

        Die letzten Tage werden dabei erneut gelesen. Ergebnis: erster geänderter
        Tag, None ohne neue Stunden.
        """
        ledger = self._ledger
        reread_all = self._reread_all
        if ledger.until is None or reread_all:
            start = await self._async_first_hour(set(stats.solar))
            if start is None:
                LOGGER.debug("Noch keine PV-Statistik vorhanden")
                self._reread_all = False  # nichts zu lesen, alten Stand behalten
                return None
            if ledger.until is None:
                ledger.meters = stats.meters
            elif self._first_ts is not None and self._first_ts < start:
                # Ganzen Tag lesen, sonst fällt nicht auf, dass ein Zähler mittags beginnt
                start = max(_day_start(_local_time(start).date()), self._first_ts)
        else:
            start = max(_day_start(self._reread_day(ledger.until)), self._first_ts or 0)
            if ledger.until >= end:
                start = end  # nichts Neues
        house_first = (
            await self._async_cached_first("house", {stats.home}) if stats.home else None
        )
        LOGGER.debug("Lese Statistik von %s bis %s", _local_time(start), _local_time(end))
        spans = await self._async_spans(stats, start, end) if start < end else None
        first_day = _local_time(start).date()
        until, kept_days = ledger.until, 0
        changed = False
        cursor = start
        while cursor < end:
            # Nur ganze Ortstage je Block, damit Tage ersetzt werden können
            chunk_end = min(
                _day_start(_local_time(cursor).date() + timedelta(days=CHUNK_DAYS)), end
            )
            hours = await self._async_fetch_hours(stats, cursor, chunk_end, house_first)
            if hours:
                stored = await self._async_db(self._db.energy, cursor, chunk_end)
                # Auf einer Kopie abgleichen: Scheitert das Speichern, gilt der alte Stand
                ledger = replace(ledger, hour_rows=dict(ledger.hour_rows))
                changes = ledger.merge(
                    [hours[ts] for ts in sorted(hours)], stored, _day, spans, self._first_ts
                )
                assert ledger.until is not None
                ledger.forget_rows_before(_day_start(self._reread_day(ledger.until)))
                kept_days += changes.kept_days
                if changes.rows or changes.delete or ledger.until != until:
                    changed, until = True, ledger.until
                    await self._async_db_write(
                        delete=changes.delete,
                        rows=changes.rows,
                        meta={"ledger": ledger.to_dict()},
                    )
                self._ledger = ledger
            cursor = chunk_end
        if ledger.until is None:
            return None
        if not ledger.complete or reread_all:
            # Für ergänzte Zähler gelten die Hinweise zum späteren Beginn. Bei einem
            # Tausch stimmen die Tage davor, sie kommen noch vom alten Zähler.
            for role, ids in stats.meters.items():
                if not kept_days or not ledger.meters.get(role):
                    ledger.meters[role] = ids
            ledger.complete = True
            assert self._state is not None
            self._state["signature"] = ""  # alles neu bewerten
            await self._async_db_write(meta={"ledger": ledger.to_dict()})
            await self._async_save_state()
            self._reread_all = False
        if changed:
            found = await self._async_db(self._db.energy_range)
            self._first_ts = found[0] if found else None
        return first_day if changed else None

    async def _async_spans(
        self, stats: EnergyStats, start: float, end: float
    ) -> dict[str, list[tuple[float, float]]] | None:
        """Zeiträume mit Statistik je Zähler, falls zum Abgleich nötig."""
        until = self._ledger.until
        if until is None:
            return None
        if not self._reread_all:
            stored = await self._async_db(self._db.energy, start, until)
            if all(_floor_hour(row.ts) in self._ledger.hour_rows for row in stored):
                return None
        spans: dict[str, list[tuple[float, float]]] = {m: [] for m in stats.energy_ids}
        cursor = start - MAX_GAP - HOUR  # auch sehen, ob ein Zähler schon vorher lief
        while cursor < end:
            chunk_end = min(cursor + CHUNK_DAYS * 86400, end)
            rows = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period,
                self.hass, dt_util.utc_from_timestamp(cursor),
                dt_util.utc_from_timestamp(chunk_end),
                stats.energy_ids, "hour", None, {"change"},
            )
            for meter, parts in spans.items():
                for row in rows.get(meter, []):
                    add_to_span(parts, _ts(row["start"]))
            cursor = chunk_end
        return spans

    @staticmethod
    def _reread_day(until: float) -> date:
        """Erster Tag, der beim nächsten Lauf erneut gelesen wird."""
        return _local_time(until).date() - timedelta(days=REWIND_DAYS)

    async def _async_value_hours(self, first_day: date | None) -> None:
        """Bewertet die gespeicherten Werte ab einem Tag (None: alle) mit Preisen.

        Lädt sie abschnittsweise, damit der Arbeitsspeicher klein bleibt.
        """
        assert self._state is not None and self._ledger.until is not None
        signature = self._signature()
        cfg = PriceSettings(
            fixed_import=self._fixed_steps["import"][-1][1],
            fixed_export=self._fixed_steps["export"][-1][1],
            feed_in_from=_local_midnight_ts(self.conf.get(CONF_FEED_IN_FROM)),
        )
        # Auf Kopien rechnen und erst am Ende übernehmen: Nach einem Fehler gilt
        # weiter der alte Stand, und nichts zählt doppelt.
        daily: dict[str, float] = {}
        counts: dict[str, int] = {}
        day_counts: dict[str, dict[str, int]] = {}
        high_prices: dict[str, dict[str, Any]] = {}
        commissioning = _local_midnight_ts(self.conf.get(CONF_COMMISSIONING_DATE)) or 0
        begin = commissioning
        if first_day is not None:
            key = first_day.isoformat()
            begin = max(begin, _day_start(first_day))
            daily = {d: v for d, v in self._state["daily"].items() if d < key}
            counts = dict(self._state["source_counts"])
            day_counts = {
                d: dict(v) for d, v in self._state["day_counts"].items() if d < key
            }
            high_prices = {k: dict(v) for k, v in self._state["high_prices"].items()}
        components = PriceComponents(self.conf.get(CONF_PRICE_COMPONENTS) or [])
        statistic_units = await self._async_statistic_units()
        # Stundenbeginn und Ersparnis je Stunde für die Statistik in Home Assistant
        times, savings = array("d"), array("d")
        last_row: HourData | None = None
        cursor = max(_floor_hour(begin), self._first_ts or 0)
        while cursor < self._ledger.until:
            block_end = cursor + CHUNK_DAYS * 86400
            stored: list[EnergyRow] = await self._async_db(self._db.energy, cursor, block_end)
            cursor = block_end
            if not stored:
                continue
            block = [row.to_data() for row in stored]
            await self._async_add_prices(block, statistic_units, cfg, high_prices, components)
            for h in block:
                # Tag der Stunde: In Zeitzonen mit halben Stunden beginnt der Ortstag
                # mitten in ihr, sie zählt dort ganz zum Vortag
                hour = _floor_hour(h.start)
                day = _day(hour)
                pstate = PriceState(day_counts.setdefault(day, {}))
                value = hour_savings(h, cfg, pstate)
                daily[day] = daily.get(day, 0.0) + value
                if times and times[-1] == hour:
                    savings[-1] += value
                else:
                    times.append(hour)
                    savings.append(value)
            last_row = block[-1]
            await asyncio.sleep(0)  # andere Aufgaben zwischendurch dranlassen
        if self._first_ts is not None:
            first_known = _day(self._first_ts)
            revalued = first_day.isoformat() if first_day else ""
            legacy_last = self._ledger.legacy_last
            if self._ledger.legacy_open and first_day is None:
                self._ledger.compare_legacy(daily)
                await self._async_db_write(meta={"ledger": self._ledger.to_dict()})
            legacy = self._ledger.legacy_daily
            if legacy_last is None and not any(day < first_known for day in legacy):
                legacy = {}  # Update von 0.5, die Statistik ist noch vollständig
            for day, value in legacy.items():
                if day < revalued or (commissioning and day < _day(commissioning)):
                    continue
                # Der letzte bzw. erste Tag kann unvollständig sein, dort gilt der höhere
                edge = legacy_last or first_known
                if day < edge or (day == edge and value > daily.get(day, 0.0)):
                    daily[day] = value
        fees: dict[str, float] = {}
        if first_day is not None:
            key = first_day.isoformat()
            fees = {d: v for d, v in self._state.get("fees", {}).items() if d < key}
        if daily:
            # Nicht für Tage vor den ersten Werten und nur bis zur letzten Stunde
            first_fee = max(first_day or date.min, date.fromisoformat(min(daily)))
            if commissioning:
                first_fee = max(first_fee, _local_time(commissioning).date())
            last = _local_time(self._ledger.until - HOUR).date()
            for day, fee in components.fees(first_fee, last).items():
                daily[day] = daily.get(day, 0.0) - fee
                fees[day] = fee
        keep_from = self._reread_day(self._ledger.until).isoformat()
        for day in [d for d in day_counts if d < keep_from]:
            for key, number in day_counts.pop(day).items():
                counts[key] = counts.get(key, 0) + number
        if last_row is not None:
            self._state["last_prices"] = final_prices(last_row, cfg)
        await self._async_write_statistics(daily, first_day, times, savings)
        self._state.update(
            daily=daily,
            fees=fees,
            source_counts=counts,
            day_counts=day_counts,
            high_prices=high_prices,
            signature=signature,
            valued_until=self._ledger.until,
            value_from=None,
            # Ältere Versionen ändern das nicht. So fällt auf, wenn eine gerechnet hat.
            stand=[signature, self._ledger.until],
        )
        self._price_hours = await self._async_db(self._db.price_hours)

    async def _async_statistics_intact(self) -> bool:
        """Passt die eigene Statistik in Home Assistant noch zum letzten Stand?

        Sonst fehlt sie noch, wurde gelöscht, oder nach einem Absturz fehlen Stunden.
        Dann wird sie vollständig neu geschrieben.
        """
        assert self._state is not None
        if (known := self._state.get("statistics")) is None:
            return False
        last = await savings_statistics.async_last_sum(self.hass)
        return last is not None and abs(last - known["sum"]) < 0.005

    async def _async_write_statistics(
        self, daily: dict[str, float], first_day: date | None, times: array, savings: array
    ) -> None:
        """Schreibt die Ersparnis je Stunde ab dem ersten geänderten Tag."""
        assert self._state is not None
        if not daily:
            return
        old = self._state["daily"]
        start = min((d for d in daily if daily[d] != old.get(d)), default=None)
        if first_day is None and (
            any(day not in daily for day in old) or not await self._async_statistics_intact()
        ):
            if self._closed:
                return
            savings_statistics.async_clear(self.hass)
            start = min(daily)
        if start is not None:
            if first_day is None:
                # Wird das lange Schreiben unterbrochen, beginnt es danach von vorn
                self._state["statistics"] = None
                await self._async_save_state()
            await savings_statistics.async_write(
                self.hass,
                savings_statistics.build_rows(daily, start, times, savings, _day, _day_start),
                lambda: self._closed,
            )
        if self._closed:
            return
        self._state["statistics"] = {"sum": sum(daily.values())}

    async def _async_check_starts(self, stats: EnergyStats) -> None:
        """Hinweise, wenn Hausverbrauch oder Netzzähler später Statistik haben als PV.

        Wurde ein Zähler seit dem Einlesen der Historie getauscht, gelten für die
        Zeit davor die Werte des alten. Dann gibt es keinen Hinweis.
        """
        begin = max(
            self._first_ts or 0,
            _local_midnight_ts(self.conf.get(CONF_COMMISSIONING_DATE)) or 0,
        )
        for hint, roles in (
            (hints.HOUSE, {"home": "house"}),
            # Der Netzbezug zählt nur zusammen mit dem Hausverbrauch
            (hints.GRID, {"grid_export": "grid_export"}
             | ({"grid_import": "grid_import"} if stats.home else {})),
        ):
            wanted: dict[str, tuple[str, dict[str, str]]] = {}
            for role, key in roles.items():
                ids = stats.meters[role]
                if not ids:
                    continue
                first = await self._async_cached_first(key, set(ids))
                placeholders = {"name": hints.entity_name(self.hass, ids[0])}
                if first is None:
                    if role == "home":
                        wanted[ids[0]] = ("house_statistics_none", placeholders)
                    continue
                tolerance = 0 if role == "home" else GRID_START_TOLERANCE
                if first > begin + tolerance and self._ledger.meters.get(role) == ids:
                    placeholders["since"] = hints.format_time(self.hass, first)
                    wanted[ids[0]] = (f"{key}_statistics", placeholders)
            self._show(hint, wanted)

    async def _async_cached_first(self, key: str, ids: set[str]) -> float | None:
        """Erste Statistik-Stunde, bis zur nächsten Neuberechnung gemerkt."""
        assert self._state is not None
        cache = self._state.setdefault("firsts", {})
        if (known := cache.get(key)) and known["ids"] == sorted(ids):
            return known["first"]
        first = await self._async_first_hour(ids)
        if first is not None:  # erst merken, wenn es Statistik gibt
            cache[key] = {"ids": sorted(ids), "first": first}
        return first

    async def _async_check_meters(self, stats: EnergyStats) -> None:
        """Hinweis bei Zählern, die seit 24 Stunden keine Werte liefern."""
        assert self._state is not None
        now = dt_util.utcnow().timestamp()
        # Externe Statistiken ("anbieter:zaehler") kommen oft Tage später.
        ids = {i for i in stats.energy_ids if ":" not in i}
        old_seen = self._state.get("meters_seen", {})
        seen = {i: old_seen.get(i, now) for i in ids}
        self._state["meters_seen"] = seen
        wanted: dict[str, tuple[str, dict[str, str]]] = {}
        if ids:
            rows = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period,
                self.hass, dt_util.utc_from_timestamp(now - 3 * 86400), None,
                ids, "hour", None, {"change"},
            )
            silent, none_active = silent_meters(
                {i: {_ts(r["start"]) for r in rows.get(i, [])} for i in ids}
            )
            if none_active and now - self._created >= 86400 + 2 * HOUR:
                silent = ids
            wanted = {
                i: ("meter_silent", {"name": hints.entity_name(self.hass, i), "entity": i})
                for i in silent
                if now - seen[i] >= 86400
                # Dafür gibt es schon den Hinweis "hat noch keine Statistik"
                and not (i == stats.home and "house" not in self._state.get("firsts", {}))
            }
        self._show(hints.SILENT, wanted)

    def _show_high_prices(self) -> None:
        assert self._state is not None
        self._show(
            hints.HIGH_PRICE,
            {
                # Zahl der Stellen: 2800 ct meldet sich neu, auch wenn 250 ct ignoriert ist
                f"{kind}_{item['entity']}_{len(str(int(abs(item['price']) * 100)))}": (
                    f"high_price_{kind}",
                    {
                        "name": hints.entity_name(self.hass, item["entity"]),
                        "price": f"{item['price'] * 100:.0f}",
                        "first": hints.format_time(self.hass, item["first"], False),
                        "last": hints.format_time(self.hass, item["last"], False),
                    },
                )
                for kind, item in self._state["high_prices"].items()
            },
        )

    def _show(self, hint: str, wanted: dict[str, tuple[str, dict[str, str]]]) -> None:
        if not self._closed:
            hints.sync_hints(self.hass, self.config_entry.entry_id, hint, wanted)

    async def _async_first_hour(self, statistic_ids: set[str]) -> float | None:
        """Beginn der ersten Stunde mit Statistik (erst Monate, dann Stunden)."""
        instance = get_instance(self.hass)
        months = await instance.async_add_executor_job(
            statistics_during_period,
            self.hass, datetime(2000, 1, 1, tzinfo=dt_util.UTC), None,
            statistic_ids, "month", None, {"change"},
        )
        month_starts = [_ts(r["start"]) for rs in months.values() for r in rs]
        if not month_starts:
            return None
        month_start = min(month_starts)
        hours = await instance.async_add_executor_job(
            statistics_during_period,
            self.hass, dt_util.utc_from_timestamp(month_start),
            dt_util.utc_from_timestamp(month_start + 32 * 86400),
            statistic_ids, "hour", None, {"change"},
        )
        hour_starts = [_ts(r["start"]) for rs in hours.values() for r in rs]
        return min(hour_starts) if hour_starts else month_start

    async def _async_statistic_units(self) -> dict[str, str | None]:
        """Preis-Entitäten und die Einheit ihrer Langzeitstatistik.

        Gilt nur für Statistikwerte. Ändert ein Sensor seine Einheit, behält die
        Statistik die alte. Verlauf und aktueller Wert bringen ihre eigene mit.
        """
        entities = sorted(
            {entity for steps in self._entity_steps.values() for _, entity in steps if entity}
        )
        if not entities:
            return {}
        meta = await get_instance(self.hass).async_add_executor_job(
            lambda: get_metadata(self.hass, statistic_ids=set(entities))
        )
        units: dict[str, str | None] = {}
        for ent in entities:
            if ent in meta:
                units[ent] = meta[ent][1].get("unit_of_measurement")
            else:
                units[ent] = None
                LOGGER.debug(
                    "%s hat keine Langzeitstatistik, nutze Zustandsverlauf und "
                    "gemerkte Preise",
                    ent,
                )
        return units

    async def _async_state_steps(
        self, entity_id: str, start_ts: float, end_ts: float, statistic_unit: str | None
    ) -> tuple[list[float], list[float]]:
        """Preisverlauf als Treppenfunktion (Zeitpunkte, Preise in €/kWh)."""
        state = self.hass.states.get(entity_id)
        unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state else None
        return await get_instance(self.hass).async_add_executor_job(
            _load_price_steps,
            self.hass,
            entity_id,
            start_ts,
            end_ts,
            self._units.get(entity_id) or unit or statistic_unit,
            (state.last_updated.timestamp(), unit) if state else None,
        )

    async def _async_fetch_hours(
        self, stats: EnergyStats, start_ts: float, end_ts: float, house_first: float | None
    ) -> dict[float, HourData]:
        """Holt alle Energiewerte im Bereich und fasst sie je Stunde zusammen."""
        energy = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            dt_util.utc_from_timestamp(start_ts),
            dt_util.utc_from_timestamp(end_ts),
            stats.energy_ids,
            "hour",
            {"energy": UnitOfEnergy.KILO_WATT_HOUR},
            {"change"},
        )
        hours: dict[float, HourData] = {}
        house: dict[float, float] = {}
        for role, ids in stats.meters.items():
            for sid in ids:
                for ts, value in _series(energy.get(sid, []), "change").items():
                    h = hours.setdefault(ts, HourData(start=ts))
                    h.rows[role] = h.rows.get(role, 0) + 1
                    h.meters.add(sid)
                    if role == "home":
                        house[ts] = value
                    else:
                        attr = "pv" if role == "solar" else role
                        setattr(h, attr, getattr(h, attr) + value)
        if stats.home and house_first is not None:
            # Nach der ersten Statistik-Stunde des Zählers: Hausverbrauch −
            # Netzbezug. Die erste Stunde enthält bei HA nur den Verbrauch ab
            # dem Anlegen des Zählers (Teilstunde). Sie läuft deshalb wie alles
            # davor über die PV-Formel (house = None). Fehlende Stunden zählen
            # 0, HA rechnet ihre Energie der nächsten Stunde zu.
            for ts, h in hours.items():
                if ts > house_first:
                    h.house = house.get(ts, 0.0)
        await self._async_add_quarters(stats, hours)
        return hours

    async def _async_add_quarters(self, stats: EnergyStats, hours: dict[float, HourData]) -> None:
        """Teilt neue Stunden mit einer Preis-Entität in Viertelstunden auf.

        Die 5-Minuten-Werte hebt Home Assistant nur einige Tage auf. Fehlen sie oder
        passen sie nicht zur Stunde, bleibt es beim Stundenwert.
        """
        oldest = dt_util.utcnow().timestamp() - FINE_DAYS * 86400
        wanted = [
            ts
            for ts in hours
            if ts >= oldest and any(step_value(s, ts) for s in self._entity_steps.values())
        ]
        if not wanted:
            return
        fine = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            dt_util.utc_from_timestamp(min(wanted)),
            dt_util.utc_from_timestamp(max(wanted) + HOUR),
            stats.energy_ids,
            "5minute",
            {"energy": UnitOfEnergy.KILO_WATT_HOUR},
            {"change"},
        )
        roles = {sid: role for role, ids in stats.meters.items() for sid in ids}
        # Zähler -> Stunde -> Werte der vier Viertelstunden
        parts: dict[str, dict[float, list[float]]] = {sid: {} for sid in roles}
        for sid in roles:
            for ts, value in _series(fine.get(sid, []), "change").items():
                hour = _floor_hour(ts)
                quarter = parts[sid].setdefault(hour, [0.0] * 4)
                quarter[int((ts - hour) // QUARTER)] += value
        for ts in wanted:
            h = hours[ts]
            if any(ts not in parts[sid] for sid in h.meters):
                continue
            pieces = [HourData(start=ts) for _ in range(4)]
            for i, piece in enumerate(pieces):
                if h.house is not None:
                    piece.house = 0.0
                for sid in h.meters:
                    role, value = roles[sid], parts[sid][ts][i]
                    if role == "home":
                        if piece.house is not None:
                            piece.house += value
                    else:
                        attr = "pv" if role == "solar" else role
                        setattr(piece, attr, getattr(piece, attr) + value)
            quarters = [(p.self_consumption, p.grid_export) for p in pieces]
            if (
                abs(sum(q[0] for q in quarters) - h.self_consumption) < 0.005
                and abs(sum(q[1] for q in quarters) - h.grid_export) < 0.005
            ):
                h.quarters = quarters

    async def _async_add_prices(
        self,
        hours: list[HourData],
        statistic_units: dict[str, str | None],
        cfg: PriceSettings,
        high_prices: dict[str, dict[str, Any]],
        components: PriceComponents,
    ) -> None:
        """Trägt Festpreise, eingetragene Preise und Preise der Entitäten ein."""
        corrections = self.conf.get(CONF_PRICE_CORRECTIONS) or []
        sections: dict[tuple[str, str], list[HourData]] = {}  # (Preisart, Entität)
        for kind in PRICE_KINDS:
            steps = self._entity_steps[kind]
            for h in hours:
                setattr(h, f"fixed_{kind}_price", step_value(self._fixed_steps[kind], h.start))
                if corrections:
                    price = corrected_price(corrections, kind, _day(h.start))
                    setattr(h, f"corrected_{kind}_price", price)
                if entity := step_value(steps, h.start):
                    sections.setdefault((kind, entity), []).append(h)
        entities = {entity for _, entity in sections}
        means: dict[str, list[dict[str, Any]]] = {}
        fine_means: dict[str, list[dict[str, Any]]] = {}
        oldest = dt_util.utcnow().timestamp() - FINE_DAYS * 86400
        fine = [h.start for h in hours if h.seconds == QUARTER and h.start >= oldest]
        if entities and fine:
            fine_means = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period,
                self.hass,
                dt_util.utc_from_timestamp(fine[0]),
                dt_util.utc_from_timestamp(fine[-1] + QUARTER),
                entities, "5minute", None, {"mean"},
            )
        if entities:
            means = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period,
                self.hass,
                dt_util.utc_from_timestamp(hours[0].start),
                dt_util.utc_from_timestamp(hours[-1].start + HOUR),
                entities, "hour", None, {"mean"},
            )
        for (kind, entity), section in sections.items():
            await self._async_entity_prices(
                kind,
                entity,
                section,
                _series(means.get(entity, []), "mean"),
                _quarter_means(_series(fine_means.get(entity, []), "mean")),
                statistic_units.get(entity),
            )
            self._note_high_prices(kind, entity, section, cfg, high_prices)
            if entity in (self.conf.get(CONF_FINAL_PRICE_ENTITIES) or {}).get(kind, ()):
                continue
            # Börsenpreis: Steuer, Aufschläge und Abzüge dazu. Gemerkt ist er ohne.
            attr = f"sensor_{kind}_price"
            final = components.import_price if kind == "import" else components.export_price
            for h in section:
                if (price := getattr(h, attr)) is not None:
                    setattr(h, attr, final(price, _local_time(h.start), h.seconds // 60))

    async def _async_entity_prices(
        self,
        kind: str,
        entity: str,
        hours: list[HourData],
        means: dict[float, float],
        fine_means: dict[float, float],
        statistic_unit: str | None,
    ) -> None:
        """Trägt die Preise einer Preis-Entität ein und merkt sie sich.

        Ein gesetzter Wert gilt ab dem Abschnitt seiner Änderung bis zur nächsten
        Änderung, auch wenn der Recorder den Verlauf gelöscht hat. Reihenfolge
        siehe resolve_entity_price. Auch Preise aus der Langzeitstatistik werden
        gemerkt: Sie gelten weiter, wenn die Entität gewechselt und gelöscht wird.
        Das Gedächtnis gehört zur Entität, damit ein Wechsel nichts löscht.
        """
        first, last = hours[0].start, hours[-1].start + hours[-1].seconds
        memory, before = await self._async_db(self._db.prices, entity, first, last)
        new_prices: dict[int, float] = {}

        def exact(h: HourData) -> float | None:
            """Mittel genau dieses Abschnitts aus der Statistik."""
            value = (means if h.seconds == HOUR else fine_means).get(h.start)
            return None if value is None else convert_price(value, statistic_unit)

        missing = [h for h in hours if exact(h) is None]
        steps: tuple[list[float], list[float]] = ([], [])
        if missing:
            steps = await self._async_state_steps(
                entity, missing[0].start, missing[-1].start + missing[-1].seconds, statistic_unit
            )
        current_value: float | None = None
        current_since: float | None = None
        if (state := self.hass.states.get(entity)) is not None:
            current_value = _state_price(state, self._units.get(entity) or statistic_unit)
            current_since = state.last_changed.timestamp()
            unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
            if isinstance(unit, str) and unit and self._units.get(entity) != unit:
                self._units[entity] = unit
                await self._async_db_write(meta={"prices": self._price_settings()})
        memory_keys = sorted(memory)
        for h in hours:
            ts = h.start
            mean = means.get(_floor_hour(ts))
            # Wert am Ende des Abschnitts: Eine Änderung gilt ab ihrem Abschnitt.
            price, _source = resolve_entity_price(
                ts,
                exact(h),
                _value_at(steps, ts + h.seconds - 1),
                memory,
                memory_keys,
                current_value,
                current_since,
                h.seconds,
                before,
                None if mean is None else convert_price(mean, statistic_unit),
            )
            if price is None:
                continue  # nie ein Wert bekannt -> Festpreis
            price = round(price, 6)
            setattr(h, f"sensor_{kind}_price", price)
            key = int(ts)
            if memory.get(key) != price:
                if key not in memory:
                    insort(memory_keys, key)
                memory[key] = new_prices[key] = price
        if new_prices:
            await self._async_db_write(prices={entity: new_prices})

    @staticmethod
    def _note_high_prices(
        kind: str,
        entity: str,
        hours: list[HourData],
        cfg: PriceSettings,
        high_prices: dict[str, dict[str, Any]],
    ) -> None:
        """Merkt sich unglaubwürdig hohe Preise, mit denen gerechnet wird."""
        for h in hours:
            price = getattr(h, f"sensor_{kind}_price")
            if price is None or abs(price) <= HIGH_PRICE:
                continue
            if getattr(h, f"corrected_{kind}_price") is not None:
                continue
            if kind == "export" and cfg.feed_in_from is not None and h.start < cfg.feed_in_from:
                continue
            item = high_prices.setdefault(
                kind, {"entity": entity, "price": price, "first": h.start, "last": h.start}
            )
            if abs(price) > abs(item["price"]):
                item.update(entity=entity, price=price)
            item["first"] = min(item["first"], h.start)
            item["last"] = max(item["last"], h.start)
