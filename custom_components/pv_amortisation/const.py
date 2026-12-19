"""Konstanten für PV Amortisation."""

from __future__ import annotations

import logging

DOMAIN = "pv_amortisation"
LOGGER = logging.getLogger(__package__)

STORAGE_VERSION = 1

CONF_INVESTMENT = "investment"
CONF_COMMISSIONING_DATE = "commissioning_date"
CONF_START_SAVINGS = "start_savings"
CONF_PRICE_IMPORT = "price_import"
CONF_PRICE_EXPORT = "price_export"
CONF_PRICE_IMPORT_ENTITY = "price_import_entity"
CONF_PRICE_EXPORT_ENTITY = "price_export_entity"
CONF_PRICE_FROM = "price_from"
CONF_FEED_IN_FROM = "feed_in_from"
CONF_HOUSE_ENTITY = "house_consumption_entity"

# Optionen, die die stündliche Rechnung verändern -> bei Änderung neu rechnen.
RECALC_KEYS = (
    CONF_COMMISSIONING_DATE,
    CONF_PRICE_IMPORT,
    CONF_PRICE_EXPORT,
    CONF_PRICE_IMPORT_ENTITY,
    CONF_PRICE_EXPORT_ENTITY,
    CONF_PRICE_FROM,
    CONF_FEED_IN_FROM,
    CONF_HOUSE_ENTITY,
)

# Größe der Abfrage-Blöcke bei einer kompletten Neuberechnung.
CHUNK_DAYS = 31
# Wartezeit nach Stundenende, bis die Langzeitstatistik sicher geschrieben ist.
STATS_DELAY_MINUTES = 15
