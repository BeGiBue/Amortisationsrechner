"""Liest die Konfiguration des Energie-Dashboards.

Unterstützt das alte Netzformat (flow_from/flow_to) und das neue,
vereinheitlichte Netzformat (stat_energy_from/stat_energy_to direkt an der
Netzquelle), sowie Batterien mit Gesamt- oder Richtungszählern.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant

from .const import LOGGER

ENERGY_DOMAIN = "energy"


@dataclass
class PricedFlow:
    """Ein Netzzähler mit optionaler Kosten-/Vergütungsstatistik."""

    stat_energy: str
    stat_money: str | None


@dataclass
class EnergyStats:
    """Statistik-IDs aus dem Energie-Dashboard."""

    solar: list[str] = field(default_factory=list)
    grid_import: list[PricedFlow] = field(default_factory=list)
    grid_export: list[PricedFlow] = field(default_factory=list)
    battery_charge: list[str] = field(default_factory=list)
    battery_discharge: list[str] = field(default_factory=list)
    # Eintrag "Hausverbrauch" im Energie-Dashboard (neuere HA-Versionen)
    home: str | None = None

    @property
    def energy_ids(self) -> set[str]:
        ids = set(self.solar) | set(self.battery_charge) | set(self.battery_discharge)
        ids |= {f.stat_energy for f in self.grid_import + self.grid_export}
        if self.home:
            ids.add(self.home)
        return ids

    @property
    def money_ids(self) -> set[str]:
        return {
            f.stat_money
            for f in self.grid_import + self.grid_export
            if f.stat_money is not None
        }


def _cost_sensors(hass: HomeAssistant) -> dict[str, str]:
    """Von HA erzeugte Kostensensoren (Energie-Statistik -> entity_id).

    Interner Speicher der Energy-Integration, daher defensiv gelesen.
    """
    data = hass.data.get(ENERGY_DOMAIN)
    if isinstance(data, dict) and isinstance(data.get("cost_sensors"), dict):
        return data["cost_sensors"]
    return {}


def _flow(stat: str | None, money: str | None, generated: dict[str, str]) -> PricedFlow | None:
    if not stat:
        return None
    return PricedFlow(stat, money or generated.get(stat))


async def async_get_energy_stats(hass: HomeAssistant) -> EnergyStats:
    """Liest die aktuelle Dashboard-Konfiguration."""
    from homeassistant.components.energy.data import async_get_manager

    manager = await async_get_manager(hass)
    prefs: dict[str, Any] = manager.data or {}
    generated = _cost_sensors(hass)
    stats = EnergyStats()

    for src in prefs.get("energy_sources", []):
        kind = src.get("type")
        if kind == "solar":
            if src.get("stat_energy_from"):
                stats.solar.append(src["stat_energy_from"])

        elif kind == "grid":
            if "flow_from" in src or "flow_to" in src:  # altes Format
                for f in src.get("flow_from", []):
                    if fl := _flow(f.get("stat_energy_from"), f.get("stat_cost"), generated):
                        stats.grid_import.append(fl)
                for f in src.get("flow_to", []):
                    if fl := _flow(f.get("stat_energy_to"), f.get("stat_compensation"), generated):
                        stats.grid_export.append(fl)
            else:  # vereinheitlichtes Format
                if fl := _flow(src.get("stat_energy_from"), src.get("stat_cost"), generated):
                    stats.grid_import.append(fl)
                if fl := _flow(src.get("stat_energy_to"), src.get("stat_compensation"), generated):
                    stats.grid_export.append(fl)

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
