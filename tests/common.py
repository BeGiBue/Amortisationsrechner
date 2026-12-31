"""Hilfen für Tests mit verschiedenen Home-Assistant-Versionen."""

from __future__ import annotations

from typing import Any

from homeassistant.components.energy import data as energy_data
from homeassistant.components.recorder.models import StatisticMetaData
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from custom_components.pv_amortisation.const import DOMAIN, STORAGE_VERSION


async def async_set_dashboard(hass: HomeAssistant, sources: list[dict[str, Any]]) -> None:
    """Trägt Quellen (Schreibweise bis 2026.12) im Energie-Dashboard ein.

    Ab Home Assistant 2027.1 werden sie mit dessen eigener Funktion in das neue
    Format übersetzt.
    """
    manager = await energy_data.async_get_manager(hass)
    if hasattr(energy_data, "source_from_legacy"):
        await manager.async_update(
            {"sources": [energy_data.source_from_legacy(s) for s in sources]}
        )
    else:
        await manager.async_update({"energy_sources": sources})


def saved_prices(entry, entity: str) -> dict[int, float]:
    """Alle gemerkten Preise einer Entität aus der Datenbank der Integration."""
    return entry.runtime_data._db.prices(entity, 0, 1e11)[0]


async def async_restart_with_files(hass: HomeAssistant, entry, energy=None, prices=None) -> None:
    """Startet neu wie beim Update von einer Version ohne Datenbank, mit deren Dateien."""
    coordinator = entry.runtime_data
    key = f"{DOMAIN}.{entry.entry_id}"
    coordinator._closed = True
    await hass.async_add_executor_job(coordinator._db.remove)
    for suffix, data in ((".energy", energy), (".prices", prices)):
        store = Store(hass, STORAGE_VERSION, key + suffix)
        await (store.async_remove() if data is None else store.async_save(data))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


def statistics_metadata(statistic_id: str, unit: str, unit_class: str | None, mean: bool):
    """Angaben zu einer Statistik, passend zur Version von Home Assistant."""
    meta = {
        "has_sum": not mean, "name": None, "source": "recorder",
        "statistic_id": statistic_id, "unit_of_measurement": unit,
    }
    known = StatisticMetaData.__annotations__
    if "unit_class" in known:
        meta["unit_class"] = unit_class
    if "mean_type" in known:
        meta["mean_type"] = int(mean)  # 0: keiner, 1: arithmetisch
    else:
        meta["has_mean"] = mean
    return meta
