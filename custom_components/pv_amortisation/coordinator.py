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
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import slugify
from homeassistant.util import dt as dt_util

from .calc import (
    HourData,
    PriceSettings,
    PriceState,
    Summary,
    clean_price_memory,
    convert_price,
    correct_mistaken_units,
    hour_savings,
    is_timestamp,
    is_valid_state,
    parse_number,
    resolve_entity_price,
    summarize,
)
from .const import (
    CHUNK_DAYS,
    CONF_COMMISSIONING_DATE,
    CONF_INVESTMENT,
    CONF_PRICE_EXPORT,
    CONF_PRICE_EXPORT_ENTITY,
    CONF_PRICE_FROM,
    CONF_FEED_IN_FROM,
    CONF_PRICE_IMPORT,
    CONF_PRICE_IMPORT_ENTITY,
    CONF_START_SAVINGS,
    DOMAIN,
    LOGGER,
    RECALC_KEYS,
    STATS_DELAY_MINUTES,
    STORAGE_VERSION,
)
from .energy_source import EnergyStats, async_get_energy_stats

HOUR = 3600


def _ts(value: Any) -> float:
    """Statistik-Zeitstempel (float oder datetime) -> UTC-Timestamp."""
    if isinstance(value, datetime):
        return value.timestamp()
    return float(value)


def _local_midnight_ts(value: str | None) -> float | None:
    if not value:
        return None
    return dt_util.start_of_local_day(date.fromisoformat(value)).timestamp()


def async_delete_house_issues(hass: HomeAssistant, entry_id: str, keep: str | None) -> None:
    """Löscht die Hinweise zum Hausverbrauch eines Eintrags, außer `keep`."""
    prefix = f"house_statistics_{entry_id}"
    for domain, issue_id in list(ir.async_get(hass).issues):
        if domain == DOMAIN and issue_id.startswith(prefix) and issue_id != keep:
            ir.async_delete_issue(hass, DOMAIN, issue_id)


def _floor_hour(ts: float) -> float:
    return ts - (ts % HOUR)


def _state_price(state: State) -> float | None:
    """Preis eines Zustands in €/kWh, umgerechnet mit seiner eigenen Einheit."""
    value = parse_number(state.state)
    if value is None:
        return None
    return convert_price(value, state.attributes.get(ATTR_UNIT_OF_MEASUREMENT))


def _load_price_steps(
    hass: HomeAssistant,
    entity_id: str,
    start_ts: float,
    end_ts: float,
    current: State | None,
    statistic_unit: str | None,
) -> tuple[list[float], list[float]]:
    """Liest den Verlauf einer Preis-Entität (läuft im Recorder-Thread).

    Auch reine Attributänderungen, sonst fehlt eine berichtigte Einheit.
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
    # Attribute über 16 KB speichert HA nicht, dann fehlt auch die Einheit.
    current_unit = current.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if current else None
    fallback_unit = current_unit or statistic_unit
    rows: list[tuple[float, float, Any]] = []
    while states:
        state = states.pop()  # verbrauchte Einträge samt Attributen freigeben
        if (number := parse_number(state.state)) is None:
            continue  # unavailable, unknown, nan
        unit = (
            state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state.attributes else fallback_unit
        )
        if not rows or rows[-1][1:] != (number, unit):
            rows.append((state.last_updated.timestamp(), number, unit))
    # Der aktuelle Wert zeigt eine Berichtigung, die nach dem Zeitraum liegt.
    if current is not None and (number := parse_number(current.state)) is not None:
        rows.append((max(end_ts, current.last_updated.timestamp()), number, current_unit))
    prices = correct_mistaken_units(rows)
    return [when for when, _ in prices], [price for _, price in prices]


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
        self._lock = asyncio.Lock()
        self._state: dict[str, Any] | None = None
        self._prices: dict[str, dict[str, float]] = {"import": {}, "export": {}}

    # ------------------------------------------------------------------ Konfig

    @property
    def conf(self) -> dict[str, Any]:
        return {**self.config_entry.data, **self.config_entry.options}

    def _signature(self) -> str:
        relevant = {k: self.conf.get(k) for k in RECALC_KEYS}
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
                self._prices, dropped = clean_price_memory(stored_prices)
                if dropped:
                    LOGGER.warning(
                        "Preisdatei enthielt %s ungültige Einträge, sie werden ignoriert",
                        dropped,
                    )
            uses_entities = bool(
                self.conf.get(CONF_PRICE_IMPORT_ENTITY)
                or self.conf.get(CONF_PRICE_EXPORT_ENTITY)
            )
            if self._state["signature"] != self._signature():
                LOGGER.info("Preis-/Datumsoptionen geändert, rechne komplett neu")
                self._reset()
                await self._store.async_save(self._state)
            elif "complete" not in self._state:
                # Stand aus 0.4.0 oder älter: einmal neu rechnen, damit Werte aus
                # dem alten Lückenschutz oder einer Doppelzählung verschwinden.
                LOGGER.info("Rechenstand einer älteren Version, rechne einmal komplett neu")
                self._reset()
                await self._store.async_save(self._state)
            elif stored_prices is None and uses_entities and self.ready:
                # Erster Start mit Preisgedächtnis: einmal neu rechnen, damit die
                # Preise aus dem noch vorhandenen Zustandsverlauf gemerkt werden.
                LOGGER.info("Preisgedächtnis neu angelegt, rechne einmal komplett neu")
                self._reset()
                await self._store.async_save(self._state)
            if stored_prices is None:
                await self._price_store.async_save(self._prices)
                self._prices_dirty = False
        self.async_set_updated_data(self._summary())

    @property
    def diagnostics(self) -> dict[str, Any]:
        st = self._state or {}
        until = st.get("processed_until")
        return {
            "berechnet_bis": dt_util.utc_from_timestamp(until).isoformat() if until else None,
            "eigene_preise_ab": dt_util.utc_from_timestamp(self.own_prices_from).isoformat()
            if self._state
            else None,
            "preisquellen_stunden": st.get("source_counts", {}),
            "gemerkte_preise_stunden": {k: len(v) for k, v in self._prices.items()},
            "berechnung_laeuft": not self.ready,
        }

    # --------------------------------------------------------------- Zustand

    def _fresh_state(self, installed_at: float | None = None) -> dict[str, Any]:
        return {
            "installed_at": installed_at or dt_util.utcnow().timestamp(),
            "signature": self._signature(),
            "processed_until": None,
            "complete": False,
            "daily": {},
            "last_import_price": None,
            "last_export_price": None,
            "source_counts": {},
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
        await self._store.async_save(self._state)

    def _reset(self) -> None:
        assert self._state is not None
        self._state = self._fresh_state(self._state["installed_at"])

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
            await self._store.async_save(self._state)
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
        start = self._state["processed_until"]
        if start is None:
            start = await self._async_history_start(stats)
            if start is None:
                LOGGER.debug("Noch keine PV-Statistik vorhanden")
                return
            self._state["history_start"] = start
        if start >= end:
            self._state["complete"] = True  # nichts Neues, Rechnung ist fertig
            return

        cfg = PriceSettings(
            # Eingabe in ct/kWh, gerechnet wird in €/kWh
            fixed_import=float(self.conf.get(CONF_PRICE_IMPORT) or 0) / 100,
            fixed_export=float(self.conf.get(CONF_PRICE_EXPORT) or 0) / 100,
            own_prices_from=self.own_prices_from,
            feed_in_from=_local_midnight_ts(self.conf.get(CONF_FEED_IN_FROM)),
        )
        statistic_units = await self._async_statistic_units()
        house_first = await self._async_house_first(stats, start)
        LOGGER.info(
            "Berechne Ersparnis von %s bis %s",
            dt_util.utc_from_timestamp(start), dt_util.utc_from_timestamp(end),
        )

        cursor = start
        while cursor < end:
            chunk_end = min(cursor + CHUNK_DAYS * 86400, end)
            hours = await self._async_fetch_hours(
                stats, cursor, chunk_end, statistic_units, house_first
            )
            # Auf Kopien rechnen und erst nach dem Block übernehmen und sichern.
            # Scheitert ein späterer Block, setzt der nächste Versuch genau hier
            # fort, ohne schon gerechnete Tage doppelt zu zählen.
            daily = dict(self._state["daily"])
            pstate = PriceState(
                self._state.get("last_import_price"),
                self._state.get("last_export_price"),
                dict(self._state["source_counts"]),
            )
            processed_until = self._state["processed_until"]
            for ts in sorted(hours):
                saving = hour_savings(hours[ts], cfg, pstate)
                key = dt_util.as_local(dt_util.utc_from_timestamp(ts)).date().isoformat()
                daily[key] = daily.get(key, 0.0) + saving
                # Nur bis zur letzten Stunde mit Daten fortschreiben: fehlt eine
                # Stunde noch (Recorder hängt hinterher), kommt sie beim nächsten Lauf.
                processed_until = ts + HOUR
            if hours:
                self._state.update(
                    daily=daily,
                    processed_until=processed_until,
                    last_import_price=pstate.last_import_price,
                    last_export_price=pstate.last_export_price,
                    source_counts=pstate.source_counts,
                )
                await self._store.async_save(self._state)
                if self._prices_dirty:
                    await self._price_store.async_save(self._prices)
                    self._prices_dirty = False
            cursor = chunk_end

        if self._state["processed_until"] is None:
            self._state["processed_until"] = start
        self._state["complete"] = True

    async def _async_house_first(
        self, stats: EnergyStats, history_start: float
    ) -> float | None:
        """Erste Stunde mit Statistik des Hausverbrauchs aus dem Energie-Dashboard.

        Wird zwischengespeichert und nur nach einer Neuberechnung oder einem
        anderen Zähler erneut abgefragt. Beginnt die Statistik später als die
        Rechnung, gilt davor die PV-Formel und es erscheint ein Hinweis.
        """
        assert self._state is not None
        entity = stats.home
        if not entity:
            self._delete_house_issues(keep=None)
            return None
        if self._state.get("house_entity") == entity and self._state.get("house_first"):
            first = self._state["house_first"]
        else:
            first = await self._async_first_hour({entity})
            if first is not None:  # erst merken, wenn es Statistik gibt
                self._state["house_entity"] = entity
                self._state["house_first"] = first

        begin = self._state.get("history_start") or history_start
        issue_id = f"house_statistics_{self.config_entry.entry_id}_{slugify(entity)}"
        if first is None or first > begin:
            self._delete_house_issues(keep=issue_id)
            state = self.hass.states.get(entity)
            name = state.name if state is not None else entity
            placeholders = {"name": name}
            if first is not None:
                fmt = "%d.%m.%Y %H:%M" if self.hass.config.language == "de" else "%Y-%m-%d %H:%M"
                placeholders["since"] = dt_util.as_local(
                    dt_util.utc_from_timestamp(first)
                ).strftime(fmt)
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="house_statistics" if first is not None else "house_statistics_none",
                translation_placeholders=placeholders,
            )
        else:
            self._delete_house_issues(keep=None)
        return first

    def _delete_house_issues(self, keep: str | None) -> None:
        """Hinweise dieses Eintrags zum Hausverbrauch löschen (außer `keep`)."""
        async_delete_house_issues(self.hass, self.config_entry.entry_id, keep)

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
        entities = [
            e
            for e in (
                self.conf.get(CONF_PRICE_IMPORT_ENTITY),
                self.conf.get(CONF_PRICE_EXPORT_ENTITY),
            )
            if e
        ]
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
                LOGGER.info(
                    "%s hat keine Langzeitstatistik, nutze Zustandsverlauf und "
                    "gemerkte Preise",
                    ent,
                )
        return units

    async def _async_state_steps(
        self, entity_id: str, start_ts: float, end_ts: float, statistic_unit: str | None
    ) -> tuple[list[float], list[float]]:
        """Preisverlauf als Treppenfunktion (Zeitpunkte, Preise in €/kWh)."""
        current = self.hass.states.get(entity_id)
        return await get_instance(self.hass).async_add_executor_job(
            _load_price_steps, self.hass, entity_id, start_ts, end_ts, current, statistic_unit
        )

    async def _async_fetch_hours(
        self,
        stats: EnergyStats,
        start_ts: float,
        end_ts: float,
        statistic_units: dict[str, str | None],
        house_first: float | None = None,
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

        for flow in stats.grid_import:
            kwh = series(energy, flow.stat_energy)
            for ts, v in kwh.items():
                h = hour(ts)
                h.grid_import += v
        for flow in stats.grid_export:
            kwh = series(energy, flow.stat_energy)
            for ts, v in kwh.items():
                h = hour(ts)
                h.grid_export += v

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

        # Eigene Preis-Entitäten: Stundenmittel aus der Langzeitstatistik,
        # sonst Zustandsverlauf (z. B. input_number), sonst bleibt None -> Festpreis.
        # Preis-Entitäten: Ein gesetzter Wert gilt ab der Stunde seiner Änderung
        # bis zur nächsten Änderung, auch wenn der Recorder den Verlauf gelöscht
        # hat. Jeder verwendete Wert wird gemerkt (siehe resolve_entity_price).
        for conf_key, attr, kind in (
            (CONF_PRICE_IMPORT_ENTITY, "sensor_import_price", "import"),
            (CONF_PRICE_EXPORT_ENTITY, "sensor_export_price", "export"),
        ):
            ent = self.conf.get(conf_key)
            if not ent:
                continue
            memory = self._prices.setdefault(kind, {})
            means = series(prices, ent, "mean")
            missing = [ts for ts in hours if ts not in means]
            steps = (
                await self._async_state_steps(
                    ent, min(missing), max(missing) + HOUR, statistic_units.get(ent)
                )
                if missing
                else ([], [])
            )
            current_value: float | None = None
            current_since: float | None = None
            if (state := self.hass.states.get(ent)) is not None:
                current_value = _state_price(state)
                current_since = state.last_changed.timestamp()
            memory_keys = sorted(int(k) for k in memory)
            own_from = self.own_prices_from
            for ts in sorted(hours):
                if ts < own_from:
                    continue  # vor "Eigene Preise gelten ab" gilt nur der Festpreis
                # Wert am Ende der Stunde: eine Änderung gilt ab ihrer Stunde.
                price, source = resolve_entity_price(
                    ts,
                    convert_price(means[ts], statistic_units.get(ent)) if ts in means else None,
                    _value_at(steps, ts + HOUR - 1),
                    memory,
                    memory_keys,
                    current_value,
                    current_since,
                )
                if price is None:
                    continue  # nie ein Wert bekannt -> Festpreis
                setattr(hours[ts], attr, price)
                if source in ("statistic", "memory"):
                    continue  # Langzeitstatistik bleibt in HA, Gedächtnis hat ihn schon
                key = str(int(ts))
                if key not in memory:
                    bisect.insort(memory_keys, int(ts))
                memory[key] = round(price, 6)
                self._prices_dirty = True

        return hours
