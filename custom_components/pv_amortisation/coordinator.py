"""Koordinator: liest Statistiken stündlich und rechnet die Ersparnis fort."""

from __future__ import annotations

import asyncio
from bisect import bisect_right, insort
from datetime import date, datetime, timedelta
import hashlib
import json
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
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .calc import (
    HourData,
    PriceSettings,
    PriceState,
    Summary,
    clean_hours,
    clean_price_memory,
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
    CONF_PRICE_FROM,
    CONF_FEED_IN_FROM,
    CONF_FINAL_PRICE_ENTITIES,
    CONF_PRICE_IMPORT,
    CONF_PRICE_IMPORT_ENTITY,
    CONF_START_SAVINGS,
    DOMAIN,
    HIGH_PRICE,
    LOGGER,
    GRID_START_TOLERANCE,
    REPRICE_KEYS,
    REWIND_DAYS,
    SAVE_EVERY_CHUNKS,
    STATS_DELAY_MINUTES,
    STORAGE_VERSION,
)
from . import hints
from .components import PriceComponents
from .energy_source import EnergyStats, async_get_energy_stats
from .lazy_store import LazyStore
from .ledger import Ledger

HOUR = 3600

# Preisart -> (Festpreis, Preis-Entität) in den Einstellungen
PRICE_KINDS = {
    "import": (CONF_PRICE_IMPORT, CONF_PRICE_IMPORT_ENTITY),
    "export": (CONF_PRICE_EXPORT, CONF_PRICE_EXPORT_ENTITY),
}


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


def _series(rows: list[dict[str, Any]], key: str) -> dict[float, float]:
    """Statistik-Zeilen als Stundenbeginn -> Wert, ohne ungültige Zahlen."""
    return {
        _ts(row["start"]): value
        for row in rows
        if (value := parse_number(row.get(key))) is not None
    }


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
        # Eigenverbrauch und Einspeisung je Stunde, Grundlage der Rechnung
        self._ledger = Ledger()
        self._ledger_store = LazyStore(
            hass, f"{DOMAIN}.{entry.entry_id}.energy", lambda: self._ledger.to_dict()
        )
        # Nach "Neu berechnen": neuer Stand, ersetzt den alten erst, wenn er fertig ist
        self._draft: Ledger | None = None
        # Gemerkte Preise der Preis-Entitäten (€/kWh je Stundenbeginn), ab wann
        # welcher Festpreis und welche Entität gilt, letzte bekannte Einheiten.
        self._price_store = LazyStore(
            hass, f"{DOMAIN}.{entry.entry_id}.prices", self._price_data
        )
        self._prices_dirty = False
        self._prices_urgent = False
        self._fixed_steps: dict[str, list[list[Any]]] = {"import": [], "export": []}
        self._entity_steps: dict[str, list[list[Any]]] = {"import": [], "export": []}
        self._units: dict[str, str] = {}
        self._known_price_from: str | None = None
        self._created = dt_util.utcnow().timestamp()
        self._closed = False
        self._lock = asyncio.Lock()
        self._state: dict[str, Any] | None = None
        # Preis-Entität -> Stundenbeginn -> Preis
        self._prices: dict[str, dict[str, float]] = {}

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
            assert self._state is not None
            stored = await self._ledger_store.async_load()
            if stored is not None:
                self._ledger, dropped = Ledger.from_dict(stored)
                if dropped:
                    LOGGER.warning(
                        "Datei mit den Stundenwerten enthielt %s ungültige Einträge, "
                        "sie werden ignoriert", dropped,
                    )
            elif self._state["daily"]:
                # Update von 0.5: Tage behalten, für die es keine Statistik mehr gibt
                # (ohne die Gebühr, sie wird beim Bewerten erneut abgezogen)
                fees = self._state.get("fees", {})
                self._ledger.legacy_daily = {
                    day: value + fees.get(day, 0.0) for day, value in self._state["daily"].items()
                }
            stored = await self._price_store.async_load()
            if stored is not None:
                self._load_prices(stored)
            if self._sync_price_settings() or stored is None:
                await self._price_store.async_save()
            if stored is None:
                self._state["signature"] = ""  # Preise neu bestimmen und merken
        self.async_set_updated_data(self._summary())

    async def async_close(self) -> None:
        """Beim Entladen: offene Werte sichern, danach nichts mehr schreiben.

        Sonst legt eine noch laufende Berechnung die Dateien nach dem Entfernen
        der Integration neu an.
        """
        self._closed = True
        if self._prices_dirty:
            self._price_store.save_later()
        await self._price_store.async_close()
        await self._ledger_store.async_close()

    # --------------------------------------------------------------- Preise

    def _load_prices(self, stored: Any) -> None:
        memory, dropped = clean_price_memory(stored)
        if not isinstance(stored, dict):
            stored = {}
        for target, key, valid in (
            (self._fixed_steps, "fixed", is_number),
            (self._entity_steps, "entities", is_entity),
        ):
            source = stored.get(key)
            for kind in PRICE_KINDS:
                target[kind], invalid = clean_steps(
                    source.get(kind) if isinstance(source, dict) else None, valid
                )
                dropped += invalid
        # "import"/"export" gehören zur zuletzt gewählten Entität, wie in 0.5
        other = stored.get("other")
        self._prices = {
            entity: clean_hours(hours)[0]
            for entity, hours in (other.items() if isinstance(other, dict) else ())
        }
        for kind, (_, entity_key) in PRICE_KINDS.items():
            steps = self._entity_steps[kind]
            entity = steps[-1][1] if steps else self.conf.get(entity_key)
            if entity:
                self._prices.setdefault(entity, {}).update(memory[kind])
        if dropped:
            LOGGER.warning(
                "Preisdatei enthielt %s ungültige Einträge, sie werden ignoriert", dropped
            )
        if isinstance(units := stored.get("units"), dict):
            self._units = {k: v for k, v in units.items() if isinstance(v, str)}
        self._known_price_from = stored.get("price_from")

    def _price_data(self) -> dict[str, Any]:
        self._prices_dirty = self._prices_urgent = False
        current = {k: steps[-1][1] if steps else None for k, steps in self._entity_steps.items()}
        return {
            **{kind: self._prices.get(entity, {}) for kind, entity in current.items()},
            "other": {e: h for e, h in self._prices.items() if h and e not in current.values()},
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
        price_from = self.conf.get(CONF_PRICE_FROM) or None
        from_changed = price_from != self._known_price_from
        changed = from_changed
        entities = {k: self.conf.get(keys[1]) or None for k, keys in PRICE_KINDS.items()}
        # Ein neues Datum zusammen mit einer neuen Entität gilt nur für diese
        replaced = {
            kind
            for kind, entity in entities.items()
            if (steps := self._entity_steps[kind]) and entity and steps[-1][1] != entity
        }
        for kind, (fixed_key, _) in PRICE_KINDS.items():
            # Eingabe in ct/kWh, gerechnet wird in €/kWh
            fixed = round(float(self.conf.get(fixed_key) or 0) / 100, 6)
            steps = self._fixed_steps[kind]
            if not steps or steps[-1][1] != fixed:
                self._fixed_steps[kind] = set_step(steps, now_hour if steps else 0, fixed)
                changed = True

            old = self._entity_steps[kind]
            start = _local_midnight_ts(price_from)
            if start is None and not old:
                # Leer: ab Installation, bei einer später gewählten Entität ab jetzt
                assert self._state is not None
                start = self._state["installed_at"]
            new = update_entity_steps(
                old,
                entities[kind],
                now_hour,
                start,
                from_changed and (not replaced or kind in replaced),
            )
            if new != old:
                self._entity_steps[kind], changed = new, True
        self._known_price_from = price_from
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

    def entity_ever_used(self, kind: str) -> bool:
        """True, wenn für diese Preisart je eine Preis-Entität gewählt war."""
        return any(step[1] for step in self._entity_steps[kind])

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
                    len(self._prices.get(e, {})) for e in {step[1] for step in steps if step[1]}
                )
                for kind, steps in self._entity_steps.items()
            },
            "berechnung_laeuft": not self.ready or self._draft is not None,
        }

    def _source_counts(self) -> dict[str, int]:
        st = self._state or {}
        total = dict(st.get("source_counts", {}))
        for counts in st.get("day_counts", {}).values():
            for key, number in counts.items():
                total[key] = total.get(key, 0) + number
        return total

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
            except Exception as err:  # noqa: BLE001
                await self._async_save_state()  # merkt sich, was noch zu bewerten ist
                raise UpdateFailed(f"Berechnung fehlgeschlagen: {err}") from err
            await self._async_save_state()
            return self._summary()

    async def async_recalculate(self) -> None:
        """Alle Stunden neu aus der Statistik lesen und bewerten (Button).

        Die bisherigen Werte bleiben sichtbar, bis der neue Stand fertig ist.
        """
        async with self._lock:
            self._draft = Ledger()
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
        if self._closed or not self._ledger.complete:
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
            or self._state["signature"] != self._signature()
            # Die Zählung der Preisquellen gibt es nur für die letzten Tage einzeln
            or (days and min(days) < self._reread_day(valued))
        )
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
        ledger = self._draft or self._ledger
        if ledger.until is None:
            start = await self._async_first_hour(set(stats.solar))
            if start is None:
                LOGGER.debug("Noch keine PV-Statistik vorhanden")
                self._draft = None  # nichts zu lesen, alten Stand behalten
                return None
            ledger.meters = ledger.last_meters = stats.meters
        else:
            if ledger.last_meters != stats.meters:
                # Der neue Zähler kennt die letzten Stunden nicht. Sie müssen
                # gesichert sein, bevor es weitergeht, sonst fehlen sie nach
                # einem Absturz.
                ledger.last_meters = stats.meters
                if ledger is self._ledger:
                    await self._ledger_store.async_save()
            start = max(
                _day_start(self._reread_day(ledger.until)),
                min(ledger.hours, default=0),
            )
            if ledger.until >= end:
                start = end  # nichts Neues
        house_first = (
            await self._async_cached_first("house", {stats.home}) if stats.home else None
        )
        LOGGER.debug("Lese Statistik von %s bis %s", _local_time(start), _local_time(end))
        first_day = _local_time(start).date()
        cursor, blocks, changed = start, 0, False
        while cursor < end and not self._closed:
            # Nur ganze Ortstage je Block, damit Tage ersetzt werden können
            chunk_end = min(
                _day_start(_local_time(cursor).date() + timedelta(days=CHUNK_DAYS)), end
            )
            hours = await self._async_fetch_hours(stats, cursor, chunk_end, house_first)
            if hours:
                ledger.merge([hours[ts] for ts in sorted(hours)], _day)
                ledger.forget_rows_before(self._reread_day(ledger.until).isoformat())
                changed = True
            cursor = chunk_end
            blocks += 1
            if ledger is self._ledger and not ledger.complete and blocks % SAVE_EVERY_CHUNKS == 0:
                await self._ledger_store.async_save()
        if self._closed:
            return None
        if not ledger.hours:
            self._draft = None
            return None
        rebuilt = not ledger.complete
        ledger.complete = True
        if self._draft is not None:
            self._ledger, self._draft = self._draft, None
        if rebuilt:
            assert self._state is not None
            self._state["signature"] = ""  # alles neu bewerten
            await self._async_save_state()
            await self._ledger_store.async_save()
        elif changed:
            self._ledger_store.save_later()
        return first_day if changed else None

    @staticmethod
    def _reread_day(until: float) -> date:
        """Erster Tag, der beim nächsten Lauf erneut gelesen wird."""
        return _local_time(until).date() - timedelta(days=REWIND_DAYS)

    async def _async_value_hours(self, first_day: date | None) -> None:
        """Bewertet die gespeicherten Stunden ab einem Tag (None: alle) mit Preisen."""
        assert self._state is not None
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
        hours = self._ledger.select(_floor_hour(begin))
        blocks: dict[float, list[HourData]] = {}
        for h in hours:
            blocks.setdefault(h.start // (CHUNK_DAYS * 86400), []).append(h)
        for block in blocks.values():
            await self._async_add_prices(
                block, statistic_units, cfg, high_prices, components
            )
            for h in block:
                day = _day(h.start)
                pstate = PriceState(day_counts.setdefault(day, {}))
                daily[day] = daily.get(day, 0.0) + hour_savings(h, cfg, pstate)
            await asyncio.sleep(0)  # andere Aufgaben zwischendurch dranlassen
        if self._ledger.hours:
            first_known = _day(min(self._ledger.hours))
            legacy = {
                day: value
                for day, value in self._ledger.legacy_daily.items()
                if day <= first_known and (not commissioning or day >= _day(commissioning))
            }
            # Beginnt die Statistik später als früher, ist ihr erster Tag unvollständig
            if any(day < first_known for day in legacy):
                revalued = first_day.isoformat() if first_day else ""
                daily.update(
                    {
                        d: v
                        for d, v in legacy.items()
                        if d >= revalued and (d < first_known or v > daily.get(d, 0.0))
                    }
                )
        assert self._ledger.until is not None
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
        if hours:
            self._state["last_prices"] = final_prices(hours[-1], cfg)
        self._state.update(
            daily=daily,
            fees=fees,
            source_counts=counts,
            day_counts=day_counts,
            high_prices=high_prices,
            signature=signature,
            valued_until=self._ledger.until,
            value_from=None,
        )
        if self._prices_urgent or (first_day is None and self._prices_dirty):
            await self._price_store.async_save()
        elif self._prices_dirty:
            self._price_store.save_later()

    async def _async_check_starts(self, stats: EnergyStats) -> None:
        """Hinweise, wenn Hausverbrauch oder Netzzähler später Statistik haben als PV.

        Wurde ein Zähler seit dem Einlesen der Historie getauscht, gelten für die
        Zeit davor die Werte des alten. Dann gibt es keinen Hinweis.
        """
        begin = max(
            min(self._ledger.hours),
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
        return hours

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
                    setattr(h, attr, final(price, _local_time(h.start)))

    async def _async_entity_prices(
        self,
        kind: str,
        entity: str,
        hours: list[HourData],
        means: dict[float, float],
        statistic_unit: str | None,
    ) -> None:
        """Trägt die Preise einer Preis-Entität in die Stunden ein und merkt sie sich.

        Ein gesetzter Wert gilt ab der Stunde seiner Änderung bis zur nächsten
        Änderung, auch wenn der Recorder den Verlauf gelöscht hat. Reihenfolge
        siehe resolve_entity_price. Auch Preise aus der Langzeitstatistik werden
        gemerkt: Sie gelten weiter, wenn die Entität gewechselt und gelöscht wird.
        Das Gedächtnis gehört zur Entität, damit ein Wechsel nichts löscht.
        """
        memory = self._prices.setdefault(entity, {})
        missing = [h.start for h in hours if h.start not in means]
        steps: tuple[list[float], list[float]] = ([], [])
        if missing:
            steps = await self._async_state_steps(
                entity, missing[0], missing[-1] + HOUR, statistic_unit
            )
        current_value: float | None = None
        current_since: float | None = None
        if (state := self.hass.states.get(entity)) is not None:
            current_value = _state_price(state, self._units.get(entity) or statistic_unit)
            current_since = state.last_changed.timestamp()
            unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
            if isinstance(unit, str) and unit and self._units.get(entity) != unit:
                self._units[entity] = unit
                self._prices_dirty = True
        memory_keys = sorted(int(k) for k in memory)
        for h in hours:
            ts = h.start
            # Wert am Ende der Stunde: eine Änderung gilt ab ihrer Stunde.
            price, source = resolve_entity_price(
                ts,
                convert_price(means[ts], statistic_unit) if ts in means else None,
                _value_at(steps, ts + HOUR - 1),
                memory,
                memory_keys,
                current_value,
                current_since,
            )
            if price is None:
                continue  # nie ein Wert bekannt -> Festpreis
            price = round(price, 6)
            setattr(h, f"sensor_{kind}_price", price)
            key = str(int(ts))
            if memory.get(key) == price:
                continue
            i = bisect_right(memory_keys, int(ts))
            if source != "statistic" and (not i or memory[str(memory_keys[i - 1])] != price):
                self._prices_urgent = True  # neuer Preis, steht evtl. nur hier
            if key not in memory:
                insort(memory_keys, int(ts))
            memory[key] = price
            self._prices_dirty = True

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
