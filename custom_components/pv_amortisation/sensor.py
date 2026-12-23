"""Sensoren: Ersparnis, Amortisation, Restbetrag, Prognose."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PVAmortisationConfigEntry
from .calc import Summary
from .entity import PVAmortisationEntity


@dataclass(frozen=True, kw_only=True)
class PVSensorDescription(SensorEntityDescription):
    value_fn: Callable[[Summary], Any]
    money: bool = False


SENSORS: tuple[PVSensorDescription, ...] = (
    PVSensorDescription(
        key="savings_total", money=True,
        state_class=SensorStateClass.TOTAL,
        value_fn=lambda s: round(s.total, 2),
    ),
    PVSensorDescription(
        key="amortisation", native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT, suggested_display_precision=1,
        value_fn=lambda s: None if s.percent is None else round(s.percent, 2),
    ),
    PVSensorDescription(
        key="remaining", money=True, value_fn=lambda s: round(s.remaining, 2),
    ),
    PVSensorDescription(
        key="payback_date", device_class=SensorDeviceClass.DATE,
        value_fn=lambda s: s.payback_date,
    ),
    PVSensorDescription(key="savings_today", money=True, value_fn=lambda s: round(s.today, 2)),
    PVSensorDescription(key="savings_month", money=True, value_fn=lambda s: round(s.month, 2)),
    PVSensorDescription(key="savings_year", money=True, value_fn=lambda s: round(s.year, 2)),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PVAmortisationConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [
            *(PVSensor(coordinator, d) for d in SENSORS),
            *(PVPriceSensor(coordinator, kind) for kind in ("import", "export")),
        ]
    )


class PVSensor(PVAmortisationEntity, SensorEntity):
    entity_description: PVSensorDescription

    def __init__(self, coordinator, description: PVSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        if description.money:
            self._attr_device_class = SensorDeviceClass.MONETARY
            self._attr_native_unit_of_measurement = coordinator.hass.config.currency
            self._attr_suggested_display_precision = 2

    @property
    def native_value(self) -> Any:
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.key == "payback_date" and self.coordinator.data is not None:
            return {"vorlaeufig": self.coordinator.data.provisional}
        if self.entity_description.key != "savings_total":
            return None
        return self.coordinator.diagnostics


class PVPriceSensor(PVAmortisationEntity, SensorEntity):
    """Preis der letzten gerechneten Stunde, mit Steuer, Aufschlägen und Abzügen."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_native_unit_of_measurement = "ct/kWh"
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator, kind: str) -> None:
        super().__init__(coordinator, f"last_price_{kind}")
        self._kind = kind

    @property
    def native_value(self) -> float | None:
        last = self.coordinator.last_price(self._kind)
        return last["price"] if last else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        last = self.coordinator.last_price(self._kind)
        return {k: last[k] for k in ("stunde", "quelle")} if last else None
