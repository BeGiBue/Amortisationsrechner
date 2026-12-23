"""Hinweise unter Einstellungen -> Reparaturen."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .const import DOMAIN

HOUSE = "house_statistics"
GRID = "grid_statistics"
SILENT = "meter_silent"
HIGH_PRICE = "high_price"
ALL_HINTS = (HOUSE, GRID, SILENT, HIGH_PRICE)


def format_time(hass: HomeAssistant, ts: float, with_time: bool = True) -> str:
    """Zeitpunkt in Ortszeit, passend zur Sprache von Home Assistant."""
    fmt = "%d.%m.%Y" if hass.config.language.startswith("de") else "%Y-%m-%d"
    if with_time:
        fmt += " %H:%M"
    return dt_util.as_local(dt_util.utc_from_timestamp(ts)).strftime(fmt)


def entity_name(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    return state.name if state is not None else entity_id


def sync_hints(
    hass: HomeAssistant,
    entry_id: str,
    hint: str,
    wanted: dict[str, tuple[str, dict[str, str]]],
) -> None:
    """Zeigt genau die gewünschten Hinweise einer Art und löscht die übrigen.

    `wanted`: Zähler oder Entität -> (Übersetzungsschlüssel, Platzhalter).
    """
    prefix = f"{hint}_{entry_id}"
    keep = {f"{prefix}_{slugify(item)}": value for item, value in wanted.items()}
    for domain, issue_id in list(ir.async_get(hass).issues):
        if domain == DOMAIN and issue_id.startswith(prefix) and issue_id not in keep:
            ir.async_delete_issue(hass, DOMAIN, issue_id)
    for issue_id, (translation_key, placeholders) in keep.items():
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=translation_key,
            translation_placeholders=placeholders,
        )


def delete_all_hints(hass: HomeAssistant, entry_id: str) -> None:
    for hint in ALL_HINTS:
        sync_hints(hass, entry_id, hint, {})
