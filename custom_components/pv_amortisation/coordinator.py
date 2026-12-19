"""Koordinator: liest Statistiken stündlich und rechnet die Ersparnis fort."""

from __future__ import annotations

import asyncio
from bisect import bisect_right
from datetime import date, datetime, timedelta
import hashlib
import json
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import state_changes_during_period
from homeassistant.components.recorder.statistics import (
    get_metadata,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .calc import (
    HourData,
    PriceSettings,
    PriceState,
    Summary,
    convert_price,
    hour_savings,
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
    CONF_HOUSE_ENTITY,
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


def _floor_hour(ts: float) -> float:
    return ts - (ts % HOUR)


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
        self._lock = asyncio.Lock()
        self._state: dict[str, Any] | None = None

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
        return bool(self._state and self._state.get("processed_until") is not None)

    async def async_initialize(self) -> None:
        """Gespeicherten Stand laden, ohne zu rechnen (schneller Setup)."""
        async with self._lock:
            await self._async_load()
            assert self._state is not None
            if self._state["signature"] != self._signature():
                LOGGER.info("Preis-/Datumsoptionen geändert, rechne komplett neu")
                self._reset()
                await self._store.async_save(self._state)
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
            "berechnung_laeuft": not self.ready,
        }

    # --------------------------------------------------------------- Zustand

    def _fresh_state(self, installed_at: float | None = None) -> dict[str, Any]:
        return {
            "installed_at": installed_at or dt_util.utcnow().timestamp(),
            "signature": self._signature(),
            "processed_until": None,
            "daily": {},
            "last_import_price": None,
            "last_export_price": None,
            "source_counts": {},
        }

    async def _async_load(self) -> None:
        stored = await self._store.async_load()
        self._state = stored or self._fresh_state()
        if stored is None:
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
        if start >= end:
            return

        cfg = PriceSettings(
            # Eingabe in ct/kWh, gerechnet wird in €/kWh
            fixed_import=float(self.conf.get(CONF_PRICE_IMPORT) or 0) / 100,
            fixed_export=float(self.conf.get(CONF_PRICE_EXPORT) or 0) / 100,
            own_prices_from=self.own_prices_from,
            feed_in_from=_local_midnight_ts(self.conf.get(CONF_FEED_IN_FROM)),
        )
        pstate = PriceState(
            self._state["last_import_price"],
            self._state["last_export_price"],
            dict(self._state["source_counts"]),
        )
        price_units = await self._async_price_units()
        LOGGER.info(
            "Berechne Ersparnis von %s bis %s",
            dt_util.utc_from_timestamp(start), dt_util.utc_from_timestamp(end),
        )
        daily: dict[str, float] = self._state["daily"]
        processed_until = start

        cursor = start
        while cursor < end:
            chunk_end = min(cursor + CHUNK_DAYS * 86400, end)
            hours = await self._async_fetch_hours(stats, cursor, chunk_end, price_units)
            for ts in sorted(hours):
                saving = hour_savings(hours[ts], cfg, pstate)
                key = dt_util.as_local(dt_util.utc_from_timestamp(ts)).date().isoformat()
                daily[key] = daily.get(key, 0.0) + saving
                processed_until = ts + HOUR
            cursor = chunk_end

        # Nur bis zur letzten Stunde mit Daten fortschreiben: fehlt eine Stunde
        # noch (Recorder hängt hinterher), wird sie beim nächsten Lauf geholt.
        self._state["processed_until"] = processed_until
        self._state["last_import_price"] = pstate.last_import_price
        self._state["last_export_price"] = pstate.last_export_price
        self._state["source_counts"] = pstate.source_counts

    async def _async_history_start(self, stats: EnergyStats) -> float | None:
        """Erste Stunde mit PV-Daten (frühestens Inbetriebnahme)."""
        rows = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            datetime(2000, 1, 1, tzinfo=dt_util.UTC),
            None,
            set(stats.solar),
            "month",
            None,
            {"change"},
        )
        starts = [_ts(r["start"]) for rs in rows.values() for r in rs]
        if not starts:
            return None
        first = min(starts)
        commissioning = _local_midnight_ts(self.conf.get(CONF_COMMISSIONING_DATE))
        if commissioning is not None:
            first = max(first, _floor_hour(commissioning))
        return first

    async def _async_price_units(self) -> dict[str, str | None]:
        """Einheit der Preis-Entitäten (Statistik-Metadaten, sonst Attribut)."""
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
            state = self.hass.states.get(ent)
            unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state else None
            if ent in meta:
                unit = meta[ent][1].get("unit_of_measurement") or unit
            units[ent] = unit
            if ent not in meta:
                LOGGER.info(
                    "%s hat keine Langzeitstatistik, nutze den Zustandsverlauf des "
                    "Recorders (davor gilt der Festpreis)",
                    ent,
                )
        return units

    async def _async_state_steps(
        self, entity_id: str, start_ts: float, end_ts: float
    ) -> tuple[list[float], list[float]]:
        """Zustandsverlauf als Treppenfunktion (Zeitpunkte, Werte)."""
        result = await get_instance(self.hass).async_add_executor_job(
            lambda: state_changes_during_period(
                self.hass,
                dt_util.utc_from_timestamp(start_ts),
                dt_util.utc_from_timestamp(end_ts),
                entity_id,
                no_attributes=True,
                include_start_time_state=True,
            )
        )
        times: list[float] = []
        values: list[float] = []
        for state in result.get(entity_id, []):
            try:
                value = float(state.state)
            except (TypeError, ValueError):
                continue  # unavailable / unknown
            times.append(state.last_changed.timestamp())
            values.append(value)
        return times, values

    async def _async_fetch_hours(
        self,
        stats: EnergyStats,
        start_ts: float,
        end_ts: float,
        price_units: dict[str, str | None],
    ) -> dict[float, HourData]:
        """Holt alle Stundenwerte im Bereich und fasst sie je Stunde zusammen."""
        instance = get_instance(self.hass)
        start = dt_util.utc_from_timestamp(start_ts)
        end = dt_util.utc_from_timestamp(end_ts)

        house_entity = self.conf.get(CONF_HOUSE_ENTITY)
        energy = await instance.async_add_executor_job(
            statistics_during_period,
            self.hass,
            start,
            end,
            stats.energy_ids | ({house_entity} if house_entity else set()),
            "hour",
            {"energy": UnitOfEnergy.KILO_WATT_HOUR},
            {"change"},
        )
        money = {}
        if stats.money_ids:
            money = await instance.async_add_executor_job(
                statistics_during_period,
                self.hass, start, end, stats.money_ids, "hour", None, {"change"},
            )
        price_ids = {e for e in price_units if e}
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
                _ts(r["start"]): float(r[key])
                for r in rows.get(stat_id, [])
                if r.get(key) is not None
            }

        hours: dict[float, HourData] = {}

        def hour(ts: float) -> HourData:
            return hours.setdefault(ts, HourData(start=ts))

        for sid in stats.solar:
            for ts, v in series(energy, sid).items():
                h = hour(ts)
                h.pv += v
                h.has_pv = True
        for sid in stats.battery_charge:
            for ts, v in series(energy, sid).items():
                hour(ts).battery_charge += v
        for sid in stats.battery_discharge:
            for ts, v in series(energy, sid).items():
                hour(ts).battery_discharge += v

        for flow in stats.grid_import:
            kwh = series(energy, flow.stat_energy)
            cost = series(money, flow.stat_money)
            for ts, v in kwh.items():
                h = hour(ts)
                h.grid_import += v
                h.has_import = True
                if ts in cost:
                    h.cost = (h.cost or 0.0) + cost[ts]
                    h.cost_kwh += v
        for flow in stats.grid_export:
            kwh = series(energy, flow.stat_energy)
            comp = series(money, flow.stat_money)
            for ts, v in kwh.items():
                h = hour(ts)
                h.grid_export += v
                if ts in comp:
                    h.compensation = (h.compensation or 0.0) + comp[ts]
                    h.compensation_kwh += v

        if house_entity:
            house = series(energy, house_entity)
            for ts, h in hours.items():
                h.house_mode = True
                h.house = house.get(ts)
            for ts, v in house.items():  # Stunden nur mit Hausverbrauch
                h = hour(ts)
                h.house_mode = True
                h.house = v

        # Eigene Preis-Entitäten: Stundenmittel aus der Langzeitstatistik,
        # sonst Zustandsverlauf (z. B. input_number), sonst bleibt None -> Festpreis.
        for conf_key, attr in (
            (CONF_PRICE_IMPORT_ENTITY, "sensor_import_price"),
            (CONF_PRICE_EXPORT_ENTITY, "sensor_export_price"),
        ):
            ent = self.conf.get(conf_key)
            if not ent:
                continue
            unit = price_units.get(ent)
            means = series(prices, ent, "mean")
            missing = [ts for ts in hours if ts not in means]
            steps = (
                await self._async_state_steps(ent, min(missing), max(missing) + HOUR)
                if missing
                else ([], [])
            )
            for ts, h in hours.items():
                if ts in means:
                    value = means[ts]
                else:
                    value = _value_at(steps, ts + HOUR / 2)
                if value is not None:
                    setattr(h, attr, convert_price(value, unit))

        return hours
