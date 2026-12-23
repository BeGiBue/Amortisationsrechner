"""Einrichtungs- und Optionen-Dialog."""

from __future__ import annotations

from datetime import date
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_COMMISSIONING_DATE,
    CONF_INVESTMENT,
    CONF_PRICE_CORRECTIONS,
    CONF_PRICE_EXPORT,
    CONF_PRICE_EXPORT_ENTITY,
    CONF_PRICE_FROM,
    CONF_FEED_IN_FROM,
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


def _price(minimum: float) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=minimum, max=200, step=0.01,
            mode=selector.NumberSelectorMode.BOX, unit_of_measurement="ct/kWh",
        )
    )


_SENSOR = selector.EntitySelector(
    selector.EntitySelectorConfig(domain=["sensor", "input_number", "number"])
)
_DATE = selector.DateSelector()

SCHEMA = vol.Schema(
    {
        vol.Required(CONF_INVESTMENT): _euro(1),
        vol.Optional(CONF_COMMISSIONING_DATE): _DATE,
        vol.Optional(CONF_START_SAVINGS, default=0): _euro(),
        vol.Required(CONF_PRICE_IMPORT): _price(0.01),
        vol.Required(CONF_PRICE_EXPORT): _price(0),  # 0: keine Vergütung
        vol.Optional(CONF_PRICE_IMPORT_ENTITY): _SENSOR,
        vol.Optional(CONF_PRICE_EXPORT_ENTITY): _SENSOR,
        vol.Optional(CONF_PRICE_FROM): _DATE,
        vol.Optional(CONF_FEED_IN_FROM): _DATE,
    }
)


CORRECTION_SCHEMA = vol.Schema(
    {
        vol.Required("kind", default="import"): selector.SelectSelector(
            selector.SelectSelectorConfig(options=["import", "export"], translation_key="price_kind")
        ),
        vol.Required("start"): _DATE,
        vol.Required("end"): _DATE,
        vol.Required("price"): _price(0),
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
    """Einstellungen ändern oder Preise für einen Zeitraum eintragen und löschen."""

    @property
    def _current(self) -> dict[str, Any]:
        return {**self.config_entry.data, **self.config_entry.options}

    @property
    def _corrections(self) -> list[dict[str, Any]]:
        return list(self._current.get(CONF_PRICE_CORRECTIONS) or [])

    def _save(self, corrections: list[dict[str, Any]]) -> ConfigFlowResult:
        return self.async_create_entry(
            data={**self._current, CONF_PRICE_CORRECTIONS: corrections}
        )

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = ["settings", "add_correction"]
        if self._corrections:
            options.append("remove_correction")
        return self.async_show_menu(step_id="init", menu_options=options)

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            if self._corrections:
                user_input = {**user_input, CONF_PRICE_CORRECTIONS: self._corrections}
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(SCHEMA, self._current),
        )

    async def async_step_add_correction(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input["end"] < user_input["start"]:
                errors["end"] = "end_before_start"
            elif user_input["kind"] == "import" and user_input["price"] <= 0:
                errors["price"] = "price_zero"
            else:
                return self._save([*self._corrections, user_input])
        return self.async_show_form(
            step_id="add_correction",
            data_schema=self.add_suggested_values_to_schema(CORRECTION_SCHEMA, user_input or {}),
            errors=errors,
        )

    async def async_step_remove_correction(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        corrections = self._corrections
        if user_input is not None:
            remove = set(user_input["remove"])
            return self._save([c for i, c in enumerate(corrections) if str(i) not in remove])
        german = self.hass.config.language.startswith("de")
        options = [
            selector.SelectOptionDict(value=str(i), label=_correction_label(c, german))
            for i, c in enumerate(corrections)
        ]
        return self.async_show_form(
            step_id="remove_correction",
            data_schema=vol.Schema(
                {
                    vol.Required("remove"): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=options, multiple=True)
                    )
                }
            ),
        )


def _correction_label(item: dict[str, Any], german: bool) -> str:
    """Z. B. "Strompreis 01.10.2026 bis 31.10.2026: 28,5 ct/kWh"."""
    price = f"{item['price']:g}"
    if not german:
        name = "Electricity price" if item["kind"] == "import" else "Feed-in tariff"
        return f"{name} {item['start']} to {item['end']}: {price} ct/kWh"
    name = "Strompreis" if item["kind"] == "import" else "Einspeisevergütung"
    start, end = (date.fromisoformat(item[k]).strftime("%d.%m.%Y") for k in ("start", "end"))
    return f"{name} {start} bis {end}: {price.replace('.', ',')} ct/kWh"
