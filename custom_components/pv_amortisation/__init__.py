"""PV Amortisation: berechnet, wann sich eine PV-Anlage bezahlt gemacht hat."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import PVAmortisationCoordinator

PLATFORMS = [Platform.SENSOR, Platform.BUTTON]

type PVAmortisationConfigEntry = ConfigEntry[PVAmortisationCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: PVAmortisationConfigEntry) -> bool:
    coordinator = PVAmortisationCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PVAmortisationConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: PVAmortisationConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
