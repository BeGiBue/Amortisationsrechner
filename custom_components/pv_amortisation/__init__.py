"""PV Amortisation: berechnet, wann sich eine PV-Anlage bezahlt gemacht hat."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store

from .const import CONF_PRICE_EXPORT, CONF_PRICE_IMPORT, DOMAIN, LOGGER, STORAGE_VERSION
from .coordinator import PVAmortisationCoordinator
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
    """v1 -> v2: Festpreise von €/kWh nach ct/kWh."""
    if entry.version == 1:
        options = dict(entry.options)
        for key in (CONF_PRICE_IMPORT, CONF_PRICE_EXPORT):
            if options.get(key) is not None:
                options[key] = round(float(options[key]) * 100, 4)
        hass.config_entries.async_update_entry(entry, options=options, version=2)
        LOGGER.info("PV Amortisation: Festpreise auf ct/kWh umgestellt")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PVAmortisationConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_close()
    return True


async def _async_reload(hass: HomeAssistant, entry: PVAmortisationConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Beim Entfernen der Integration Hinweise und Speicherdateien löschen."""
    delete_all_hints(hass, entry.entry_id)
    for key in (f"{DOMAIN}.{entry.entry_id}", f"{DOMAIN}.{entry.entry_id}.prices"):
        await Store(hass, STORAGE_VERSION, key).async_remove()
