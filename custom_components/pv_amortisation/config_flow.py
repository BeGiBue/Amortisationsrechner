"""Einrichtungs- und Optionen-Dialog."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_COMMISSIONING_DATE,
    CONF_INVESTMENT,
    CONF_PRICE_EXPORT,
    CONF_PRICE_EXPORT_ENTITY,
    CONF_PRICE_FROM,
    CONF_FEED_IN_FROM,
    CONF_HOUSE_ENTITY,
    CONF_PRICE_IMPORT,
    CONF_PRICE_IMPORT_ENTITY,
    CONF_START_SAVINGS,
    DOMAIN,
)
from .energy_source import async_get_energy_stats


def _euro(step: float = 0.01) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=0, step=step, mode=selector.NumberSelectorMode.BOX, unit_of_measurement="€"
        )
    )


def _price() -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=0.01, max=200, step=0.01,
            mode=selector.NumberSelectorMode.BOX, unit_of_measurement="ct/kWh",
        )
    )


_SENSOR = selector.EntitySelector(
    selector.EntitySelectorConfig(domain=["sensor", "input_number", "number"])
)
_DATE = selector.DateSelector()
_ENERGY = selector.EntitySelector(
    selector.EntitySelectorConfig(domain="sensor", device_class="energy")
)

SCHEMA = vol.Schema(
    {
        vol.Required(CONF_INVESTMENT): _euro(1),
        vol.Optional(CONF_COMMISSIONING_DATE): _DATE,
        vol.Optional(CONF_START_SAVINGS, default=0): _euro(),
        vol.Optional(CONF_HOUSE_ENTITY): _ENERGY,
        vol.Required(CONF_PRICE_IMPORT): _price(),
        vol.Required(CONF_PRICE_EXPORT): _price(),
        vol.Optional(CONF_PRICE_IMPORT_ENTITY): _SENSOR,
        vol.Optional(CONF_PRICE_EXPORT_ENTITY): _SENSOR,
        vol.Optional(CONF_PRICE_FROM): _DATE,
        vol.Optional(CONF_FEED_IN_FROM): _DATE,
    }
)


class PVAmortisationConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 2  # 2: Festpreise in ct/kWh statt €/kWh

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")

        errors: dict[str, str] = {}
        if user_input is not None:
            stats = await async_get_energy_stats(self.hass)
            if not stats.solar:
                errors["base"] = "no_solar"
            else:
                return self.async_create_entry(title="PV Amortisation", data={}, options=user_input)

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(SCHEMA, user_input or {}),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        return PVAmortisationOptionsFlow()


class PVAmortisationOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(SCHEMA, current),
        )
