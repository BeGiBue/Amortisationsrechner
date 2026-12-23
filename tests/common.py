"""Hilfen für Tests mit verschiedenen Home-Assistant-Versionen."""

from __future__ import annotations

from typing import Any

from homeassistant.components.energy import data as energy_data
from homeassistant.core import HomeAssistant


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
