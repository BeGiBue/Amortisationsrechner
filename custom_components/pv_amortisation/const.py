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
CONF_PRICE_FROM = "price_from"  # Beginn der Strompreis-Entität
CONF_PRICE_EXPORT_FROM = "price_export_from"  # Beginn der Vergütungs-Entität
CONF_FEED_IN_FROM = "feed_in_from"
# Liste von {"kind": "import"/"export", "start", "end": JJJJ-MM-TT, "price": ct/kWh}
CONF_PRICE_CORRECTIONS = "price_corrections"
# Aufschläge, Steuer, Marktprämie und Gebühren, Aufbau siehe components.py
CONF_PRICE_COMPONENTS = "price_components"
# {"import": [...], "export": [...]}: Entitäten, die schon den Endpreis liefern
CONF_FINAL_PRICE_ENTITIES = "final_price_entities"

# Optionen, die auch vergangene Stunden verändern -> bei Änderung neu bewerten.
# Festpreise und Preis-Entitäten kommen über ihre Zeitachsen dazu.
REPRICE_KEYS = (
    CONF_COMMISSIONING_DATE,
    CONF_FEED_IN_FROM,
    CONF_PRICE_CORRECTIONS,
    CONF_PRICE_COMPONENTS,
    CONF_FINAL_PRICE_ENTITIES,
)

# Größe der Abfrage-Blöcke bei einer kompletten Neuberechnung.
CHUNK_DAYS = 31
# Wartezeit nach Stundenende, bis die Langzeitstatistik sicher geschrieben ist.
STATS_DELAY_MINUTES = 15
# So viele bereits gerechnete Tage liest jeder Lauf erneut, damit verspätete
# Statistik (z. B. von Cloud-Wechselrichtern) nachgeholt wird.
REWIND_DAYS = 3
# Preise über diesem Betrag (€/kWh) gelten als unglaubwürdig -> Hinweis.
HIGH_PRICE = 2.0
# So viele Tage hebt Home Assistant 5-Minuten-Werte normalerweise auf. Nur daraus
# lassen sich Viertelstunden bilden.
FINE_DAYS = 11
# Netzzähler dürfen so viel später beginnen als die PV-Anlage, ohne Hinweis (Sekunden).
GRID_START_TOLERANCE = 86400
