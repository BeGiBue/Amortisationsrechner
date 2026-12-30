"""Einrichtungs- und Optionen-Dialog."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.util import dt as dt_util

from . import components
from .const import (
    CONF_COMMISSIONING_DATE,
    CONF_FINAL_PRICE_ENTITIES,
    CONF_INVESTMENT,
    CONF_PRICE_COMPONENTS,
    CONF_PRICE_CORRECTIONS,
    CONF_PRICE_EXPORT,
    CONF_PRICE_EXPORT_ENTITY,
    CONF_PRICE_EXPORT_FROM,
    CONF_PRICE_FROM,
    CONF_FEED_IN_FROM,
    CONF_PRICE_IMPORT,
    CONF_PRICE_IMPORT_ENTITY,
    CONF_START_SAVINGS,
    DOMAIN,
)
from .energy_source import async_get_energy_stats
from .labels import component_label, correction_label, month_label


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
        vol.Optional(CONF_PRICE_FROM): _DATE,
        vol.Optional(CONF_PRICE_EXPORT_ENTITY): _SENSOR,
        vol.Optional(CONF_PRICE_EXPORT_FROM): _DATE,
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


def _number(
    minimum: float, maximum: float, unit: str, step: float = 0.01
) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=minimum, max=maximum, step=step,
            mode=selector.NumberSelectorMode.BOX, unit_of_measurement=unit,
        )
    )


SURCHARGE_SCHEMA = vol.Schema(
    {
        vol.Required("value"): _number(-100, 200, "ct/kWh", 0.001),
        vol.Required("start"): _DATE,
        vol.Optional("end"): _DATE,
        vol.Optional("time_from"): selector.TimeSelector(),
        vol.Optional("time_to"): selector.TimeSelector(),
        vol.Optional("months"): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[str(month) for month in range(1, 13)],
                multiple=True, translation_key="month",
            )
        ),
    }
)
VAT_SCHEMA = vol.Schema(
    {vol.Required("value"): _number(0, 100, "%"), vol.Required("start"): _DATE}
)
DEDUCTION_SCHEMA = vol.Schema(
    {vol.Required("value"): _number(0, 100, "ct/kWh", 0.001), vol.Required("start"): _DATE}
)
FEE_SCHEMA = vol.Schema(
    {vol.Required("value"): _number(0, 1000, "€"), vol.Required("start"): _DATE}
)
PRICE_TYPE = selector.SelectSelector(
    selector.SelectSelectorConfig(options=["market", "final"], translation_key="price_type")
)
ENTITY_KEYS = {"import": CONF_PRICE_IMPORT_ENTITY, "export": CONF_PRICE_EXPORT_ENTITY}
# So viele zurückliegende Monate stehen für die Marktprämie zur Auswahl.
PREMIUM_MONTHS = 60


class PVAmortisationConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 2  # 2: Festpreise in ct/kWh statt €/kWh
    MINOR_VERSION = 2  # 2: eigenes Datum für die Vergütungs-Entität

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
    """Einstellungen, Preise für einen Zeitraum, Aufschläge und Gebühren."""

    def __init__(self) -> None:
        self._pending: dict[str, Any] = {}
        self._to_ask: list[str] = []
        self._question_errors: dict[str, str] = {}

    @property
    def _current(self) -> dict[str, Any]:
        return {**self.config_entry.data, **self.config_entry.options}

    @property
    def _corrections(self) -> list[dict[str, Any]]:
        return list(self._current.get(CONF_PRICE_CORRECTIONS) or [])

    @property
    def _components(self) -> list[dict[str, Any]]:
        return list(self._current.get(CONF_PRICE_COMPONENTS) or [])

    @property
    def _german(self) -> bool:
        return self.hass.config.language.startswith("de")

    def _save(self, key: str, items: list[dict[str, Any]]) -> ConfigFlowResult:
        return self.async_create_entry(data={**self._current, key: items})

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = ["settings", "add_correction"]
        if self._corrections:
            options.append("remove_correction")
        options.append("market_price")
        return self.async_show_menu(step_id="init", menu_options=options)

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            lists = {
                key: items
                for key in (
                    CONF_PRICE_CORRECTIONS, CONF_PRICE_COMPONENTS, CONF_FINAL_PRICE_ENTITIES
                )
                if (items := self._current.get(key))
            }
            self._pending = {**user_input, **lists}
            return self._ask_about_components()
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(SCHEMA, self._current),
        )

    def _ask_about_components(self) -> ConfigFlowResult:
        """Rückfragen nach dem Wechsel einer Preis-Entität.

        Liefert die neue schon den Endpreis, dürfen Steuer und Aufschläge nicht
        dazukommen. Und die Gebühr soll nach dem Ausstieg nicht weiterlaufen.
        """
        new, old = self._pending, self._current
        items = new.get(CONF_PRICE_COMPONENTS) or []
        self._to_ask = [
            f"{side}_price_type"
            for side, key in ENTITY_KEYS.items()
            if new.get(key)
            and new[key] != old.get(key)
            and components.has_entries(items, side)
        ]
        export = old.get(CONF_PRICE_EXPORT_ENTITY)
        if (
            export
            and new.get(CONF_PRICE_EXPORT_ENTITY) != export
            and components.fee_active(items, dt_util.now().date())
        ):
            self._to_ask.append("fee_end")
        return self._next_question()

    def _next_question(self) -> ConfigFlowResult:
        if not self._to_ask:
            return self.async_create_entry(data=self._pending)
        step = self._to_ask[0]
        if step == "fee_end":
            price_from = self._pending.get(CONF_PRICE_EXPORT_FROM)
            dated = price_from and price_from != self._current.get(CONF_PRICE_EXPORT_FROM)
            today = dt_util.now().date().isoformat()
            return self.async_show_form(
                step_id=step,
                data_schema=vol.Schema(
                    {
                        vol.Required("keep"): selector.SelectSelector(
                            selector.SelectSelectorConfig(
                                options=["end", "keep"], translation_key="fee_end"
                            )
                        ),
                        vol.Optional(
                            "end", description={"suggested_value": price_from if dated else today}
                        ): _DATE,
                    }
                ),
                errors=self._question_errors,
            )
        side = step.split("_")[0]
        entity = self._pending[ENTITY_KEYS[side]]
        state = self.hass.states.get(entity)
        return self.async_show_form(
            step_id=step,
            data_schema=vol.Schema({vol.Required("price_type"): PRICE_TYPE}),
            description_placeholders={"name": state.name if state else entity},
        )

    def _set_price_type(self, data: dict[str, Any], side: str, price_type: str) -> None:
        """Merkt sich, ob die gewählte Entität Börsen- oder Endpreise liefert."""
        final = {k: list(v) for k, v in (data.get(CONF_FINAL_PRICE_ENTITIES) or {}).items()}
        entity = data[ENTITY_KEYS[side]]
        entities = [e for e in final.get(side, []) if e != entity]
        if price_type == "final":
            entities.append(entity)
        final[side] = entities
        data[CONF_FINAL_PRICE_ENTITIES] = final

    def _answer_price_type(self, side: str, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        if user_input is not None:
            self._set_price_type(self._pending, side, user_input["price_type"])
            self._to_ask.remove(f"{side}_price_type")
        return self._next_question()

    async def async_step_import_price_type(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self._answer_price_type("import", user_input)

    async def async_step_export_price_type(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self._answer_price_type("export", user_input)

    async def async_step_fee_end(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        self._question_errors = {}
        if user_input is not None:
            if user_input["keep"] == "end" and not user_input.get("end"):
                self._question_errors = {"end": "date_missing"}
                return self._next_question()
            if user_input["keep"] == "end":
                self._pending[CONF_PRICE_COMPONENTS] = components.end_fee(
                    self._pending[CONF_PRICE_COMPONENTS], user_input["end"]
                )
            self._to_ask.remove("fee_end")
        return self._next_question()

    async def async_step_price_type(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ändert, welche der je gewählten Entitäten schon den Endpreis liefern."""
        current = self._current
        used = {side: found for side in ENTITY_KEYS if (found := self._entities_ever_used(side))}
        final = {k: list(v) for k, v in (current.get(CONF_FINAL_PRICE_ENTITIES) or {}).items()}
        if user_input is not None:
            for side, entities in used.items():
                others = [e for e in final.get(side, []) if e not in entities]
                final[side] = others + user_input.get(side, [])
            return self.async_create_entry(data={**current, CONF_FINAL_PRICE_ENTITIES: final})

        def label(entity: str) -> str:
            state = self.hass.states.get(entity)
            return f"{state.name} ({entity})" if state else entity

        return self.async_show_form(
            step_id="price_type",
            data_schema=vol.Schema(
                {
                    # Kein Vorgabewert: Sonst ließe sich die Auswahl nicht leeren
                    vol.Optional(
                        side,
                        description={
                            "suggested_value": [e for e in entities if e in final.get(side, [])]
                        },
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                selector.SelectOptionDict(value=e, label=label(e))
                                for e in entities
                            ],
                            multiple=True,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    )
                    for side, entities in used.items()
                }
            ),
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
                return self._save(
                    CONF_PRICE_CORRECTIONS, [*self._corrections, user_input]
                )
        return self.async_show_form(
            step_id="add_correction",
            data_schema=self.add_suggested_values_to_schema(CORRECTION_SCHEMA, user_input or {}),
            errors=errors,
        )

    async def async_step_remove_correction(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self._remove(
            "remove_correction", CONF_PRICE_CORRECTIONS, correction_label, user_input
        )

    def _remove(
        self,
        step_id: str,
        key: str,
        label: Callable[[dict[str, Any], bool], str],
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        items = list(self._current.get(key) or [])
        if user_input is not None:
            remove = set(user_input["remove"])
            return self._save(key, [c for i, c in enumerate(items) if str(i) not in remove])
        options = [
            selector.SelectOptionDict(value=str(i), label=label(c, self._german))
            for i, c in enumerate(items)
        ]
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(
                {
                    vol.Required("remove"): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=options, multiple=True)
                    )
                }
            ),
        )

    # ------------------------------------------ Aufschläge, Marktprämie, Gebühren

    async def async_step_market_price(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        options = [
            components.IMPORT_SURCHARGE,
            components.IMPORT_VAT,
            components.EXPORT_PREMIUM,
            components.EXPORT_DEDUCTION,
            components.EXPORT_FEE,
        ]
        if self._open_surcharges:
            options.insert(1, "end_surcharge")
        if self._components and any(self._entities_ever_used(side) for side in ENTITY_KEYS):
            options.append("price_type")
        if self._components:
            options.append("remove_component")
        return self.async_show_menu(step_id="market_price", menu_options=options)

    def _entities_ever_used(self, side: str) -> list[str]:
        """Alle für diesen Preis je gewählten Entitäten, die aktuelle zuerst."""
        coordinator = getattr(self.config_entry, "runtime_data", None)
        used = coordinator.entities_ever_used(side) if coordinator is not None else []
        current = self._current.get(ENTITY_KEYS[side])
        return list(dict.fromkeys([*([current] if current else []), *used]))

    def _add_component(
        self,
        kind: str,
        schema: vol.Schema,
        user_input: dict[str, Any] | None,
        errors: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        errors = errors or {}
        # Die Gebühr zählt immer, alles andere nur mit einer Preis-Entität
        side = kind.split("_")[0]
        if kind != components.EXPORT_FEE and not self._entities_ever_used(side):
            return self.async_abort(reason=f"no_{side}_entity")
        if user_input is not None and not errors:
            new = {"type": kind, **user_input}
            if new in self._components:
                errors["base"] = "duplicate"
            else:
                return self._save(
                    CONF_PRICE_COMPONENTS, components.add_component(self._components, new)
                )
        suggested = user_input or {"start": dt_util.now().date().isoformat()}
        return self.async_show_form(
            step_id=kind,
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )

    async def async_step_import_surcharge(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("end") and user_input["end"] < user_input["start"]:
                errors["end"] = "end_before_start"
            if bool(user_input.get("time_from")) != bool(user_input.get("time_to")):
                errors["time_to"] = "time_incomplete"
            elif user_input.get("time_from") and user_input["time_from"] == user_input["time_to"]:
                errors["time_to"] = "time_equal"
        return self._add_component(
            components.IMPORT_SURCHARGE, SURCHARGE_SCHEMA, user_input, errors
        )

    @property
    def _open_surcharges(self) -> dict[str, dict[str, Any]]:
        """Aufschläge ohne Ende, nach ihrer Stelle in der Liste."""
        return {
            str(i): item
            for i, item in enumerate(self._components)
            if item["type"] == components.IMPORT_SURCHARGE and not item.get("end")
        }

    async def async_step_end_surcharge(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Aufschlag zu einem Tag beenden, damit alte Stunden ihn behalten."""
        surcharges = self._open_surcharges
        errors: dict[str, str] = {}
        if user_input is not None:
            end, chosen = user_input["end"], set(user_input["entries"])
            if any(end < surcharges[key]["start"] for key in chosen):
                errors["end"] = "end_before_start"
            else:
                return self._save(
                    CONF_PRICE_COMPONENTS,
                    [
                        {**item, "end": end} if str(i) in chosen else item
                        for i, item in enumerate(self._components)
                    ],
                )
        schema = vol.Schema(
            {
                vol.Required("entries"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(
                                value=key, label=component_label(item, self._german)
                            )
                            for key, item in surcharges.items()
                        ],
                        multiple=True,
                    )
                ),
                vol.Required("end"): _DATE,
            }
        )
        return self.async_show_form(
            step_id="end_surcharge",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )

    async def async_step_import_vat(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self._add_component(components.IMPORT_VAT, VAT_SCHEMA, user_input)

    async def async_step_export_deduction(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self._add_component(components.EXPORT_DEDUCTION, DEDUCTION_SCHEMA, user_input)

    async def async_step_export_fee(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self._add_component(components.EXPORT_FEE, FEE_SCHEMA, user_input)

    async def async_step_export_premium(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        today = dt_util.now().date()
        current = today.year * 12 + today.month - 1
        months = [
            f"{n // 12}-{n % 12 + 1:02d}" for n in range(current, current - PREMIUM_MONTHS, -1)
        ]
        schema = vol.Schema(
            {
                # Vorauswahl: der letzte abgeschlossene Monat
                vol.Required("month", default=months[1]): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(
                                value=month, label=month_label(month, self._german)
                            )
                            for month in months
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required("value"): _number(0, 100, "ct/kWh", 0.001),
            }
        )
        return self._add_component(components.EXPORT_PREMIUM, schema, user_input)

    async def async_step_remove_component(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self._remove(
            "remove_component", CONF_PRICE_COMPONENTS, component_label, user_input
        )
