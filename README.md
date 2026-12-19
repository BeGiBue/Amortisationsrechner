# PV Amortisation für Home Assistant

Berechnet, wie viel deine PV-Anlage schon eingespart hat und wann sie sich bezahlt macht. Die Energiemengen kommen direkt aus dem **Energie-Dashboard** von Home Assistant, inklusive der bereits aufgezeichneten Vergangenheit.

## Installation

1. In HACS → Benutzerdefinierte Repositories → `https://github.com/BeGiBue/Amortisationsrechner` als Typ *Integration* hinzufügen.
2. „PV Amortisation“ installieren und Home Assistant neu starten.
3. Einstellungen → Geräte & Dienste → Integration hinzufügen → **PV Amortisation**.

Voraussetzung: Im Energie-Dashboard ist eine PV-Anlage eingetragen (Netz und Batterie, falls vorhanden, ebenfalls).

## Einstellungen

| Feld | Bedeutung |
|---|---|
| Anschaffungskosten | Gesamtkosten inkl. Batterie. Bei Erweiterungen einfach erhöhen. |
| Inbetriebnahme | Statistik vor diesem Tag wird ignoriert (optional). |
| Ersparnis vor Statistikbeginn | Ersparnis aus der Zeit, bevor HA Daten hatte, z. B. aus der Wechselrichter-App (optional). |
| Hausverbrauch-Sensor | Optional. kWh-Zähler des gesamten Hausverbrauchs. Gesetzt: Eigenverbrauch = Hausverbrauch − Netzbezug. |
| Strompreis / Einspeisevergütung (Festpreis) | Rückfallwert in ct/kWh. |
| Strompreis-Entität / Vergütungs-Entität | Eigene Preise als `sensor`, `input_number` oder `number`, z. B. Tibber (optional). Einheit €/kWh, ct/kWh oder €/MWh; ohne Einheit gelten Werte ab 1 als ct/kWh. |
| Eigene Preise gelten ab | Ab diesem Tag gelten deine eigenen Preise. Leer = ab Installation der Integration. |
| Einspeisevergütung ab | Vor diesem Tag wird Einspeisung mit 0 bewertet, z. B. bis zur Anmeldung beim Netzbetreiber. Leer = immer Vergütung. |

Alle Werte sind später unter *Konfigurieren* änderbar. Änderungen an Preisen oder Daten lösen eine komplette Neuberechnung aus.

## Rechnung

Pro Stunde:

```
Eigenverbrauch = Hausverbrauch − Netzbezug                                  (mit Hausverbrauch-Sensor)
Eigenverbrauch = PV − Einspeisung − Batterieladung + Batterieentladung    (ohne, aus dem Energie-Dashboard)
Ersparnis      = Eigenverbrauch × Strompreis + Einspeisung × Vergütung
```

Die Variante mit Hausverbrauch ist unabhängig davon, ob der PV-Zähler DC oder AC misst. Fehlende Zählerwerte: Fehlt der PV-Wert einer Stunde (z. B. Wechselrichter nachts offline), gilt PV = 0 und der Eigenverbrauch wird nicht negativ. Fehlt Hausverbrauch oder Netzbezug, wird nur die Einspeisung gewertet. Die Stunden je Fall stehen im Attribut `preisquellen_stunden` (`self_pv`, `self_pv_missing`, `self_house`, `self_missing_rows`).

Welcher Preis gilt:

- **Ab „Eigene Preise gelten ab“**: Preis-Entität (Stundenmittel aus der Langzeitstatistik, sonst Zustandsverlauf des Recorders) → Festpreis.
- **Davor**: Kosten aus dem Energie-Dashboard (Kosten ÷ Netzbezug der Stunde) → zuletzt bekannter Dashboard-Preis → Festpreis.

Hat die Entität keine Langzeitstatistik (z. B. `input_number`), wird ihr Zustandsverlauf genutzt. Der Recorder hebt den standardmäßig 10 Tage auf; für ältere Stunden gilt dann der Festpreis.

**Prognose:** Restbetrag ÷ durchschnittliche Ersparnis pro Tag der letzten 365 Tage (bei jüngeren Anlagen: der bisherigen Laufzeit). Im ersten Jahr daher saisonal verzerrt.

Nicht berücksichtigt: Wartung, Versicherung, Degradation, Finanzierung.

## Entitäten

| Entität | Inhalt |
|---|---|
| Ersparnis gesamt | € seit Inbetriebnahme inkl. Startwert. Attribute: berechnet bis, eigene Preise ab, Stunden je Preisquelle. |
| Amortisation | % der Anschaffungskosten |
| Restbetrag | € bis zur Amortisation |
| Amortisiert am | Tatsächliches oder prognostiziertes Datum |
| Ersparnis heute / diesen Monat / dieses Jahr | € |
| Neu berechnen (Button) | Rechnet die gesamte Historie neu |

## Funktionsweise

Beim ersten Start wird die gesamte Statistik einmal im Hintergrund ausgewertet (in Monatsblöcken); bis dahin sind die Sensoren „nicht verfügbar“. Danach werden alle 30 Minuten nur die neu hinzugekommenen Stunden verarbeitet. Der Zwischenstand liegt in `.storage/pv_amortisation.<id>`.

Die Integration liest die Konfiguration des Energie-Dashboards über interne Home-Assistant-Funktionen. Ein HA-Update kann das ändern. Bei Fehlern bitte ein Issue mit Debug-Log öffnen.

## Entwicklung

```
python -m pytest tests
```
