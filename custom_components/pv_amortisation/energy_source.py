"""Liest die Konfiguration des Energie-Dashboards.

Unterstützt die Quellenliste bis Home Assistant 2026.12 (`energy_sources` mit
type grid/solar/battery/home) und ab 2027.1 (`sources` mit resource und type
meter/production/storage/home). Netzquellen gibt es im alten Format
(flow_from/flow_to) und vereinheitlicht (stat_energy_from/stat_energy_to direkt
an der Quelle), Batterien mit Gesamt- oder Richtungszählern.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant

from .const import LOGGER

# Quellenarten ab Home Assistant 2027.1 -> Bezeichnung davor
_ELECTRICITY_KINDS = {
    "meter": "grid",
    "production": "solar",
    "storage": "battery",
    "home": "home",
}


@dataclass
class EnergyStats:
    """Statistik-IDs aus dem Energie-Dashboard."""

    solar: list[str] = field(default_factory=list)
    grid_import: list[str] = field(default_factory=list)
    grid_export: list[str] = field(default_factory=list)
    battery_charge: list[str] = field(default_factory=list)
    battery_discharge: list[str] = field(default_factory=list)
    # Eintrag "Hausverbrauch" im Energie-Dashboard (neuere HA-Versionen)
    home: str | None = None

    @property
    def energy_ids(self) -> set[str]:
        ids = set(self.solar) | set(self.battery_charge) | set(self.battery_discharge)
        ids |= set(self.grid_import) | set(self.grid_export)
        if self.home:
            ids.add(self.home)
        return ids

    @property
    def meters(self) -> dict[str, list[str]]:
        """Alle Zähler nach Art."""
        return {
            "solar": sorted(self.solar),
            "grid_import": sorted(self.grid_import),
            "grid_export": sorted(self.grid_export),
            "battery_charge": sorted(self.battery_charge),
            "battery_discharge": sorted(self.battery_discharge),
            "home": [self.home] if self.home else [],
        }


def _electricity_sources(prefs: dict[str, Any]) -> list[tuple[str | None, dict[str, Any]]]:
    """Stromquellen beider Formate als (Art in alter Bezeichnung, Quelle)."""
    result: list[tuple[str | None, dict[str, Any]]] = []
    for src in prefs.get("sources") or prefs.get("energy_sources") or []:
        if "resource" not in src:
            result.append((src.get("type"), src))
        elif src["resource"] == "electricity":
            # Gas, Wasser und Wärme haben ebenfalls type "meter"
            result.append((_ELECTRICITY_KINDS.get(src.get("type")), src))
    return result


async def async_get_energy_stats(hass: HomeAssistant) -> EnergyStats:
    """Liest die aktuelle Dashboard-Konfiguration."""
    from homeassistant.components.energy.data import async_get_manager

    manager = await async_get_manager(hass)
    prefs: dict[str, Any] = manager.data or {}
    stats = EnergyStats()

    for kind, src in _electricity_sources(prefs):
        if kind == "solar":
            if src.get("stat_energy_from"):
                stats.solar.append(src["stat_energy_from"])

        elif kind == "grid":
            # altes Format: Listen flow_from/flow_to, sonst direkt an der Quelle
            for flow in src.get("flow_from", [src]):
                if flow.get("stat_energy_from"):
                    stats.grid_import.append(flow["stat_energy_from"])
            for flow in src.get("flow_to", [src]):
                if flow.get("stat_energy_to"):
                    stats.grid_export.append(flow["stat_energy_to"])

        elif kind == "home":
            if src.get("stat_energy_to"):
                stats.home = src["stat_energy_to"]

        elif kind == "battery":
            if src.get("stat_energy_to") or src.get("stat_energy_from"):
                # Gesamtzähler: "to" = Laden, "from" = Entladen
                if src.get("stat_energy_to"):
                    stats.battery_charge.append(src["stat_energy_to"])
                if src.get("stat_energy_from"):
                    stats.battery_discharge.append(src["stat_energy_from"])
            else:
                for key in ("stat_energy_from_grid", "stat_energy_from_solar"):
                    if src.get(key):
                        stats.battery_charge.append(src[key])
                for key in ("stat_energy_to_home", "stat_energy_to_grid"):
                    if src.get(key):
                        stats.battery_discharge.append(src[key])

    LOGGER.debug("Energie-Dashboard gelesen: %s", stats)
    return stats
