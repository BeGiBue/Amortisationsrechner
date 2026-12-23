"""Koordinator: liest Statistiken stündlich und rechnet die Ersparnis fort."""

from __future__ import annotations

import asyncio
import bisect
from bisect import bisect_right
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
    clean_price_memory,
    clean_steps,
    convert_price,
    corrected_price,
    hour_savings,
    is_entity,
    is_price,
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
    CONF_PRICE_CORRECTIONS,
    CONF_PRICE_EXPORT,
    CONF_PRICE_EXPORT_ENTITY,
    CONF_PRICE_FROM,
    CONF_FEED_IN_FROM,
    CONF_PRICE_IMPORT,
    CONF_PRICE_IMPORT_ENTITY,
    CONF_START_SAVINGS,
    DOMAIN,
    HIGH_PRICE,
    LOGGER,
    PRICE_SAVE_DELAY,
    RECALC_KEYS,
    REWIND_DAYS,
    STATS_DELAY_MINUTES,
    STORAGE_VERSION,
)
from . import hints
from .energy_source import EnergyStats, async_get_energy_stats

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
        # Gemerkte Preise der Preis-Entitäten (€/kWh je Stundenbeginn). Eigene
        # Datei, damit "Neu berechnen" sie nicht löscht.
        self._price_store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.prices", atomic_writes=True
        )
        self._prices_dirty = False
        self._price_save_pending = False
        # Ab wann welcher Festpreis und welche Preis-Entität gilt, letzte bekannte
        # Einheiten. Liegt mit in der Preisdatei.
        self._fixed_steps: dict[str, list[list[Any]]] = {"import": [], "export": []}
        self._entity_steps: dict[str, list[list[Any]]] = {"import": [], "export": []}
        self._units: dict[str, str] = {}
        self._known_price_from: str | None = None
        self._created = dt_util.utcnow().timestamp()
        self._closed = False
        self._lock = asyncio.Lock()
        self._state: dict[str, Any] | None = None
        self._prices: dict[str, dict[str, float]] = {"import": {}, "export": {}}

    # ------------------------------------------------------------------ Konfig

    @property
    def conf(self) -> dict[str, Any]:
        return {**self.config_entry.data, **self.config_entry.options}

    def _signature(self) -> str:
        relevant = {k: self.conf.get(k) or None for k in RECALC_KEYS}
        return hashlib.sha1(json.dumps(relevant, sort_keys=True).encode()).hexdigest()

    @property
    def own_prices_from(self) -> float:
        """Ab wann eigene Preise gelten (Standard: Installation der Integration)."""
        configured = _local_midnight_ts(self.conf.get(CONF_PRICE_FROM))
        if configured is not None:
            return configured
        assert self._state is not None
        return self._state["installed_at"]

    @property
    def ready(self) -> bool:
        """True, sobald die Historie einmal komplett berechnet wurde."""
        if not self._state:
            return False
        if "complete" in self._state:
            return bool(self._state["complete"])
        return self._state.get("processed_until") is not None  # Stand vor 0.5

    async def async_initialize(self) -> None:
        """Gespeicherten Stand laden, ohne zu rechnen (schneller Setup)."""
        async with self._lock:
            await self._async_load()
            assert self._state is not None
            stored_prices = await self._price_store.async_load()
            if stored_prices is not None:
                self._load_prices(stored_prices)
            changed, retroactive = self._sync_price_settings()
            if self._state["signature"] != self._signature() or retroactive:
                LOGGER.info("Preis-/Datumsoptionen geändert oder Update, rechne komplett neu")
                self._reset()
                await self._async_save_state()
            if stored_prices is None or changed:
                await self._async_save_prices()
        self.async_set_updated_data(self._summary())

    async def async_close(self) -> None:
        """Beim Entladen: offene Preise sichern, danach nichts mehr schreiben.

        Sonst legt eine noch laufende Berechnung die Dateien nach dem Entfernen
        der Integration neu an.
        """
        if self._price_save_pending or self._prices_dirty:
            await self._async_save_prices()
        self._closed = True

    # --------------------------------------------------------------- Preise

    def _load_prices(self, stored: Any) -> None:
        self._prices, dropped = clean_price_memory(stored)
        if dropped:
            LOGGER.warning(
                "Preisdatei enthielt %s ungültige Einträge, sie werden ignoriert", dropped
            )
        if not isinstance(stored, dict):
            return
        for target, key, valid in (
            (self._fixed_steps, "fixed", is_price),
            (self._entity_steps, "entities", is_entity),
        ):
            source = stored.get(key)
            for kind in PRICE_KINDS:
                target[kind] = clean_steps(
                    source.get(kind) if isinstance(source, dict) else None, valid
                )
        if isinstance(units := stored.get("units"), dict):
            self._units = {k: v for k, v in units.items() if isinstance(v, str)}
        self._known_price_from = stored.get("price_from")

    def _price_data(self) -> dict[str, Any]:
        self._price_save_pending = False
        self._prices_dirty = False
        return {
            **self._prices,
            "fixed": self._fixed_steps,
            "entities": self._entity_steps,
            "units": self._units,
            "price_from": self._known_price_from,
        }

    async def _async_save_prices(self) -> None:
        if not self._closed:
            await self._price_store.async_save(self._price_data())

    async def _async_save_state(self) -> None:
        if not self._closed:
            assert self._state is not None
            await self._store.async_save(self._state)

    def _sync_price_settings(self) -> tuple[bool, bool]:
        """Übernimmt geänderte Festpreise und Preis-Entitäten ab der laufenden Stunde.

        Bereits gerechnete Stunden behalten so ihren Preis. Ergebnis: etwas
        geändert, Änderung wirkt auf vergangene Stunden.
        """
        now_hour = _floor_hour(dt_util.utcnow().timestamp())
        price_from = self.conf.get(CONF_PRICE_FROM) or None
        from_ts = _local_midnight_ts(price_from)
        from_changed = price_from != self._known_price_from
        changed, retroactive = from_changed, False
        for kind, (fixed_key, entity_key) in PRICE_KINDS.items():
            # Eingabe in ct/kWh, gerechnet wird in €/kWh
            fixed = round(float(self.conf.get(fixed_key) or 0) / 100, 6)
            steps = self._fixed_steps[kind]
            if not steps:
                self._fixed_steps[kind], changed = [[0, fixed]], True
            elif steps[-1][1] != fixed:
                self._fixed_steps[kind], changed = set_step(steps, now_hour, fixed), True

            old = self._entity_steps[kind]
            new, begin = update_entity_steps(
                old, self.conf.get(entity_key) or None, now_hour, from_ts, from_changed
            )
            if new == old:
                continue
            self._entity_steps[kind], changed = new, True
            if begin < now_hour:
                retroactive = True
                # Preise der vorherigen Entität gelten hier nicht mehr
                if begin:
                    self._prices[kind] = {
                        k: v for k, v in self._prices[kind].items() if int(k) < begin
                    }
        self._known_price_from = price_from
        return changed, retroactive

    @property
    def diagnostics(self) -> dict[str, Any]:
        st = self._state or {}
        until = st.get("processed_until")
        return {
            "berechnet_bis": _local_time(until).isoformat() if until else None,
            "eigene_preise_ab": _local_time(self.own_prices_from).isoformat()
            if self._state
            else None,
            "preisquellen_stunden": self._source_counts(),
            "gemerkte_preise_stunden": {k: len(v) for k, v in self._prices.items()},
            "berechnung_laeuft": not self.ready,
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
            "signature": self._signature(),
            "processed_until": None,
            "complete": False,
            "daily": {},
            "source_counts": {},
            # Zählung der letzten Tage, damit sie erneut gerechnet werden können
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

    def _reset(self) -> None:
        assert self._state is not None
        seen = self._state.get("meters_seen", {})
        self._state = self._fresh_state(self._state["installed_at"])
        self._state["meters_seen"] = seen

    # ----------------------------------------------------------------- Update

    async def _async_update_data(self) -> Summary:
        async with self._lock:
            if self._state is None:
                await self._async_load()
            assert self._state is not None
            if self._state["signature"] != self._signature():
                LOGGER.info("Preis-/Datumsoptionen geändert, rechne komplett neu")
                self._reset()
            try:
                await self._async_process()
            except UpdateFailed:
                raise
            except Exception as err:  # noqa: BLE001
                raise UpdateFailed(f"Berechnung fehlgeschlagen: {err}") from err
            await self._async_save_state()
            return self._summary()

    async def async_recalculate(self) -> None:
        """Komplette Neuberechnung (Button)."""
        async with self._lock:
            if self._state is None:
                await self._async_load()
            self._reset()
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
        first_run = self._state["processed_until"] is None
        if first_run:
            start = await self._async_history_start(stats)
            if start is None:
                LOGGER.debug("Noch keine PV-Statistik vorhanden")
                return
            self._state["history_start"] = start
            self._state["meters"] = stats.meters
        else:
            start = self._rewind_start(stats)
        rewound = not first_run and start < self._state["processed_until"]
        await self._async_check_meters(stats)
        if (self._state["processed_until"] or start) >= end:
            self._state["complete"] = True  # nichts Neues, Rechnung ist fertig
            self._show_high_prices()
            return

        cfg = PriceSettings(
            fixed_import=self._fixed_steps["import"][-1][1],
            fixed_export=self._fixed_steps["export"][-1][1],
            own_prices_from=self.own_prices_from,
            feed_in_from=_local_midnight_ts(self.conf.get(CONF_FEED_IN_FROM)),
        )
        statistic_units = await self._async_statistic_units()
        house_first = await self._async_house_first(stats)
        await self._async_check_grid_start(stats)
        LOGGER.debug("Berechne Ersparnis von %s bis %s", _local_time(start), _local_time(end))

        cursor = start
        while cursor < end and not self._closed:
            chunk_end = min(cursor + CHUNK_DAYS * 86400, end)
            high_prices = {k: dict(v) for k, v in self._state["high_prices"].items()}
            hours = await self._async_fetch_hours(
                stats, cursor, chunk_end, statistic_units, house_first, cfg, high_prices
            )
            # Auf Kopien rechnen und erst nach dem Block übernehmen und sichern.
            # Scheitert ein späterer Block, setzt der nächste Versuch genau hier
            # fort, ohne schon gerechnete Tage doppelt zu zählen.
            daily = dict(self._state["daily"])
            counts = dict(self._state["source_counts"])
            day_counts = {k: dict(v) for k, v in self._state["day_counts"].items()}
            processed_until = self._state["processed_until"]
            if cursor == start and rewound:
                if hours and max(hours) + HOUR < processed_until:
                    # Statistik der letzten Tage ist gerade unvollständig
                    LOGGER.debug("Statistik reicht nicht bis zum letzten Stand, warte")
                    return
                self._forget_days_from(_local_time(start).date(), daily, day_counts)
            for ts in sorted(hours):
                day = _local_time(ts).date().isoformat()
                pstate = PriceState(day_counts.setdefault(day, {}))
                daily[day] = daily.get(day, 0.0) + hour_savings(hours[ts], cfg, pstate)
                # Nur bis zur letzten Stunde mit Daten fortschreiben: fehlt eine
                # Stunde noch (Recorder hängt hinterher), kommt sie beim nächsten Lauf.
                processed_until = ts + HOUR
            if hours:
                keep_from = self._rewind_day(processed_until).isoformat()
                for day in [d for d in day_counts if d < keep_from]:
                    for key, number in day_counts.pop(day).items():
                        counts[key] = counts.get(key, 0) + number
                self._state.update(
                    daily=daily,
                    processed_until=processed_until,
                    source_counts=counts,
                    day_counts=day_counts,
                    high_prices=high_prices,
                )
                await self._async_save_state()
                if self._prices_dirty:
                    if not self._state["complete"]:
                        await self._async_save_prices()
                    elif not self._price_save_pending and not self._closed:
                        self._price_save_pending = True
                        self._price_store.async_delay_save(self._price_data, PRICE_SAVE_DELAY)
            cursor = chunk_end

        if self._closed:
            return
        if self._state["processed_until"] is None:
            self._state["processed_until"] = start
        self._state["complete"] = True
        self._show_high_prices()

    def _rewind_day(self, processed_until: float) -> date:
        """Erster Tag, der beim nächsten Lauf erneut gerechnet wird."""
        return _local_time(processed_until).date() - timedelta(days=REWIND_DAYS)

    def _rewind_start(self, stats: EnergyStats) -> float:
        """Beginn eines Laufs: die letzten Tage noch einmal, ab Mitternacht.

        Wurden Zähler im Energie-Dashboard getauscht, bleiben die Tage bis dahin
        stehen. Der neue Zähler hat für sie meist noch keine Werte.
        """
        assert self._state is not None
        processed_until = self._state["processed_until"]
        meters = stats.meters
        if self._state.get("meters", meters) != meters:
            next_day = _local_time(processed_until - 1).date() + timedelta(days=1)
            self._state["keep_until"] = dt_util.start_of_local_day(next_day).timestamp()
        self._state["meters"] = meters
        day = self._rewind_day(processed_until)
        midnight = dt_util.start_of_local_day(day).timestamp()
        start = max(
            _ceil_hour(midnight),
            self._state.get("history_start") or 0,
            _ceil_hour(self._state.get("keep_until") or 0),
        )
        return min(start, processed_until)

    @staticmethod
    def _forget_days_from(
        first: date,
        daily: dict[str, float],
        day_counts: dict[str, dict[str, int]],
    ) -> None:
        """Entfernt Tage, die gleich neu gerechnet werden (verändert die Kopien)."""
        for days in (daily, day_counts):
            for day in [d for d in days if d >= first.isoformat()]:
                del days[day]

    async def _async_house_first(self, stats: EnergyStats) -> float | None:
        """Erste Stunde mit Statistik des Hausverbrauchs aus dem Energie-Dashboard.

        Wird zwischengespeichert und nur nach einer Neuberechnung oder einem
        anderen Zähler erneut abgefragt. Beginnt die Statistik später als die
        Rechnung, gilt davor die PV-Formel und es erscheint ein Hinweis.
        """
        assert self._state is not None
        entity = stats.home
        wanted: dict[str, tuple[str, dict[str, str]]] = {}
        first = None
        if entity:
            first = await self._async_cached_first("house", {entity})
            name = hints.entity_name(self.hass, entity)
            if first is None:
                wanted[entity] = ("house_statistics_none", {"name": name})
            elif first > self._state["history_start"]:
                since = hints.format_time(self.hass, first)
                wanted[entity] = ("house_statistics", {"name": name, "since": since})
        self._show(hints.HOUSE, wanted)
        return first

    async def _async_check_grid_start(self, stats: EnergyStats) -> None:
        """Hinweis, wenn ein Netzzähler erst später Statistik hat als die PV-Anlage.

        Der Netzbezug zählt nur zusammen mit dem Hausverbrauch.
        """
        assert self._state is not None
        wanted: dict[str, tuple[str, dict[str, str]]] = {}
        for key, ids in (
            ("grid_export", stats.grid_export),
            ("grid_import", stats.grid_import if stats.home else []),
        ):
            if not ids:
                continue
            first = await self._async_cached_first(key, set(ids))
            if first is not None and first > self._state["history_start"]:
                wanted[ids[0]] = (
                    f"{key}_statistics",
                    {
                        "name": hints.entity_name(self.hass, ids[0]),
                        "since": hints.format_time(self.hass, first),
                    },
                )
        self._show(hints.GRID, wanted)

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
                f"{kind}_{item['entity']}": (
                    f"high_price_{kind}",
                    {
                        "name": hints.entity_name(self.hass, item["entity"]),
                        "price": f"{item['price'] * 100:.0f}",
                        "first": hints.format_time(self.hass, item["first"]),
                        "last": hints.format_time(self.hass, item["last"] + HOUR),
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

    async def _async_history_start(self, stats: EnergyStats) -> float | None:
        """Erste Stunde mit PV-Daten (frühestens Inbetriebnahme)."""
        first = await self._async_first_hour(set(stats.solar))
        if first is None:
            return None
        commissioning = _local_midnight_ts(self.conf.get(CONF_COMMISSIONING_DATE))
        if commissioning is not None:
            first = max(first, _floor_hour(commissioning))
        return first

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
        self,
        stats: EnergyStats,
        start_ts: float,
        end_ts: float,
        statistic_units: dict[str, str | None],
        house_first: float | None,
        cfg: PriceSettings,
        high_prices: dict[str, dict[str, Any]],
    ) -> dict[float, HourData]:
        """Holt alle Stundenwerte im Bereich und fasst sie je Stunde zusammen."""
        instance = get_instance(self.hass)
        start = dt_util.utc_from_timestamp(start_ts)
        end = dt_util.utc_from_timestamp(end_ts)

        house_entity = stats.home
        energy = await instance.async_add_executor_job(
            statistics_during_period,
            self.hass,
            start,
            end,
            stats.energy_ids,
            "hour",
            {"energy": UnitOfEnergy.KILO_WATT_HOUR},
            {"change"},
        )
        price_ids = {e for e in statistic_units if e}
        prices = {}
        if price_ids:
            prices = await instance.async_add_executor_job(
                statistics_during_period,
                self.hass, start, end, price_ids, "hour", None, {"mean"},
            )

        def series(rows: dict, stat_id: str | None, key: str = "change") -> dict[float, float]:
            if stat_id is None:
                return {}
            return {
                _ts(r["start"]): value
                for r in rows.get(stat_id, [])
                if (value := parse_number(r.get(key))) is not None
            }

        hours: dict[float, HourData] = {}

        def hour(ts: float) -> HourData:
            return hours.setdefault(ts, HourData(start=ts))

        for sid in stats.solar:
            for ts, v in series(energy, sid).items():
                hour(ts).pv += v
        for sid in stats.battery_charge:
            for ts, v in series(energy, sid).items():
                hour(ts).battery_charge += v
        for sid in stats.battery_discharge:
            for ts, v in series(energy, sid).items():
                hour(ts).battery_discharge += v

        for sid in stats.grid_import:
            for ts, v in series(energy, sid).items():
                hour(ts).grid_import += v
        for sid in stats.grid_export:
            for ts, v in series(energy, sid).items():
                hour(ts).grid_export += v

        if house_entity and house_first is not None:
            house = series(energy, house_entity)
            for ts in house:
                hour(ts)
            # Nach der ersten Statistik-Stunde des Zählers: Hausverbrauch −
            # Netzbezug. Die erste Stunde enthält bei HA nur den Verbrauch ab
            # dem Anlegen des Zählers (Teilstunde). Sie läuft deshalb wie alles
            # davor über die PV-Formel (house = None). Fehlende Stunden zählen
            # 0, HA rechnet ihre Energie der nächsten Stunde zu.
            for ts, h in hours.items():
                if ts > house_first:
                    h.house = house.get(ts, 0.0)

        corrections = self.conf.get(CONF_PRICE_CORRECTIONS) or []
        for kind in PRICE_KINDS:
            by_entity: dict[str, list[float]] = {}
            for ts, h in hours.items():
                setattr(h, f"fixed_{kind}_price", step_value(self._fixed_steps[kind], ts))
                if corrections:
                    day = _local_time(ts).date().isoformat()
                    setattr(h, f"corrected_{kind}_price", corrected_price(corrections, kind, day))
                # Vor "Eigene Preise gelten ab" gilt nur der Festpreis
                if ts >= cfg.own_prices_from and (
                    entity := step_value(self._entity_steps[kind], ts)
                ):
                    by_entity.setdefault(entity, []).append(ts)
            for entity, times in sorted(by_entity.items(), key=lambda item: min(item[1])):
                await self._async_entity_prices(
                    kind,
                    entity,
                    [hours[ts] for ts in sorted(times)],
                    series(prices, entity, "mean"),
                    statistic_units.get(entity),
                )
                self._note_high_prices(
                    kind, entity, [hours[ts] for ts in sorted(times)], cfg, high_prices
                )
        return hours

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
        """
        memory = self._prices[kind]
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
            price, _source = resolve_entity_price(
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
            if key not in memory:
                bisect.insort(memory_keys, int(ts))
            if memory.get(key) != price:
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
