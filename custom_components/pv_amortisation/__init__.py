"""PV Amortisation: berechnet, wann sich eine PV-Anlage bezahlt gemacht hat."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store

from . import savings_statistics
from .const import (
    CONF_PRICE_EXPORT,
    CONF_PRICE_EXPORT_FROM,
    CONF_PRICE_FROM,
    CONF_PRICE_IMPORT,
    DOMAIN,
    LOGGER,
    STORAGE_VERSION,
)
from .coordinator import PVAmortisationCoordinator, database_path
from .database import Database
from .hints import delete_all_hints

PLATFORMS = [Platform.SENSOR, Platform.BUTTON]

type PVAmortisationConfigEntry = ConfigEntry[PVAmortisationCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: PVAmortisationConfigEntry) -> bool:
    coordinator = PVAmortisationCoordinator(hass, entry)
    # Nur gespeicherten Stand laden. Die (evtl. lange) Berechnung der Historie
    # läuft im Hintergrund, damit Einrichtung und HA-Start nicht warten müssen.
    await coordinator.async_initialize()
    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def _async_calculate(_hass: HomeAssistant) -> None:
        entry.async_create_background_task(
            hass, coordinator.async_refresh(), f"{DOMAIN}_initial_calculation"
        )

    # Erst nach dem HA-Start rechnen: Vorher sind Preis-Entitäten evtl. noch
    # nicht geladen und ihre Einheit ist unbekannt.
    entry.async_on_unload(async_at_started(hass, _async_calculate))
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Übernimmt Einstellungen älterer Versionen.

    v1 -> v2: Festpreise von €/kWh nach ct/kWh. v2.1 -> v2.2: eigenes Datum für die
    Vergütung. Mit der kleinen Versionsnummer bleibt der Rückweg auf 0.7 möglich.
    """
    if entry.version == 1:
        options = dict(entry.options)
        for key in (CONF_PRICE_IMPORT, CONF_PRICE_EXPORT):
            if options.get(key) is not None:
                options[key] = round(float(options[key]) * 100, 4)
        hass.config_entries.async_update_entry(entry, options=options, version=2)
        LOGGER.info("PV Amortisation: Festpreise auf ct/kWh umgestellt")
    if entry.version == 2 and entry.minor_version < 2:
        options = dict(entry.options)
        if options.get(CONF_PRICE_FROM) and not options.get(CONF_PRICE_EXPORT_FROM):
            options[CONF_PRICE_EXPORT_FROM] = options[CONF_PRICE_FROM]
        hass.config_entries.async_update_entry(entry, options=options, minor_version=2)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PVAmortisationConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_close()
    return True


async def _async_reload(hass: HomeAssistant, entry: PVAmortisationConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Beim Entfernen der Integration Hinweise, Statistik und Dateien löschen."""
    delete_all_hints(hass, entry.entry_id)
    for suffix in ("", ".prices", ".energy"):
        await Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}{suffix}").async_remove()
    await hass.async_add_executor_job(Database(database_path(hass, entry.entry_id)).remove)
    savings_statistics.async_clear(hass)
