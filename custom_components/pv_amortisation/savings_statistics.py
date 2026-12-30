"""Ersparnis je Stunde als eigene Statistik in Home Assistant.

Damit folgen Statistik-Karten der Datumsauswahl des Energie-Dashboards, auch für die
Zeit vor der Installation. Die Summe jedes Tages entspricht genau dem Tageswert der
Integration.
"""

from __future__ import annotations

from array import array
import asyncio
from collections.abc import Callable, Iterator
import contextlib
from datetime import date
from itertools import islice
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticMetaData
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import DOMAIN

STATISTIC_ID = f"{DOMAIN}:savings"
ROWS_PER_JOB = 2000
JOB_TIMEOUT = 60


def _metadata(hass: HomeAssistant) -> StatisticMetaData:
    german = hass.config.language.startswith("de")
    metadata: dict[str, Any] = {
        "source": DOMAIN,
        "statistic_id": STATISTIC_ID,
        "name": "PV Amortisation Ersparnis" if german else "PV Amortisation savings",
        "unit_of_measurement": hass.config.currency,
        "has_sum": True,
    }
    # Je nach Version von Home Assistant heißen die Angaben zum Mittelwert anders
    known = StatisticMetaData.__annotations__
    if "mean_type" in known:
        from homeassistant.components.recorder.models import StatisticMeanType

        metadata["mean_type"] = StatisticMeanType.NONE
    else:
        metadata["has_mean"] = False
    if "unit_class" in known:
        metadata["unit_class"] = None
    return metadata  # type: ignore[return-value]


async def async_last_sum(hass: HomeAssistant) -> float | None:
    """Summe der letzten Stunde in der Statistik, None ohne Statistik."""
    last = await get_instance(hass).async_add_executor_job(
        get_last_statistics, hass, 1, STATISTIC_ID, True, {"sum"}
    )
    rows = last.get(STATISTIC_ID)
    return rows[0].get("sum") if rows else None


def build_rows(
    daily: dict[str, float],
    first: str,
    times: array,
    savings: array,
    day_of: Callable[[float], str],
    day_start: Callable[[date], float],
) -> Iterator[tuple[float, float]]:
    """(Stundenbeginn, laufende Summe) ab dem Tag `first`.

    Was nicht aus Stunden kommt (Monatsgebühr, alte Tage ohne Stundenwerte), steht in
    der ersten Stunde des Tages.
    """
    total = sum(value for day, value in daily.items() if day < first)
    by_day: dict[str, list[int]] = {}
    for i, ts in enumerate(times):
        by_day.setdefault(day_of(ts), []).append(i)
    for day in sorted(d for d in daily if d >= first):
        hours = by_day.get(day)
        if not hours:
            total += daily[day]
            yield day_start(date.fromisoformat(day)), total
            continue
        end = total + daily[day]
        total += daily[day] - sum(savings[i] for i in hours)
        for i in hours:
            total += savings[i]
            yield times[i], total if i != hours[-1] else end
        total = end


async def async_write(
    hass: HomeAssistant, rows: Iterator[tuple[float, float]], stopped: Callable[[], bool]
) -> None:
    metadata = _metadata(hass)
    while not stopped() and (job := list(islice(rows, ROWS_PER_JOB))):
        async_add_external_statistics(
            hass,
            metadata,
            [
                {"start": dt_util.utc_from_timestamp(ts), "state": total, "sum": total}
                for ts, total in job
            ],
        )
        if len(job) == ROWS_PER_JOB:
            # Erst weiter, wenn Home Assistant das Paket gespeichert hat. Sonst liegt
            # die ganze Historie im Arbeitsspeicher und andere Werte müssen warten.
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(JOB_TIMEOUT):
                    await get_instance(hass).async_block_till_done()


def async_clear(hass: HomeAssistant) -> None:
    get_instance(hass).async_clear_statistics([STATISTIC_ID])
