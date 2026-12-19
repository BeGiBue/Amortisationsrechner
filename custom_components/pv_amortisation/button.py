"""Button: komplette Neuberechnung."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PVAmortisationConfigEntry
from .entity import PVAmortisationEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PVAmortisationConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([RecalculateButton(entry.runtime_data, "recalculate")])


class RecalculateButton(PVAmortisationEntity, ButtonEntity):
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def available(self) -> bool:
        return True

    async def async_press(self) -> None:
        await self.coordinator.async_recalculate()
