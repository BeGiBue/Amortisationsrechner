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
| Hausverbrauch-Sensor | Optional. kWh-Zähler für den gesamten Verbrauch im Haus, ohne das Laden der Batterie. Ein Balkonkraftwerk gehört dazu, wenn seine Kosten in den Anschaffungskosten stecken. |
| Strompreis / Einspeisevergütung (Festpreis) | Rückfallwert in ct/kWh, mindestens 0,01. |
| Strompreis-Entität / Vergütungs-Entität | Eigene Preise als `sensor`, `input_number` oder `number`, z. B. Tibber (optional). Einheit €/kWh, ct/kWh oder €/MWh; ohne Einheit gelten Werte ab 1 als ct/kWh. Jeder gelesene Preis wird gemerkt. |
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

Mit Hausverbrauch-Sensor zählen nur Werte von der Wechselstromseite. Das ist genauer, wenn der Wechselrichter die PV-Erzeugung auf der Modulseite (DC) misst, wie viele Hybridwechselrichter. Für Stunden vor der ersten Statistik des Sensors rechnet die Integration mit der PV-Formel und meldet das unter Einstellungen → Reparaturen.

Fehlt in der Statistik eine Stunde, schreibt Home Assistant deren Energie der nächsten vorhandenen Stunde zu. Die Integration rechnet deshalb ohne Sonderregel weiter. Eine einzelne Stunde kann dann negativ sein, die Tagessumme stimmt. Wie viele Stunden mit welcher Formel gerechnet wurden, steht im Attribut `preisquellen_stunden` (`self_house`, `self_pv`).

Welcher Preis gilt:

- **Ab „Eigene Preise gelten ab“**: Preis-Entität (Stundenmittel aus der Langzeitstatistik, sonst Zustandsverlauf des Recorders) → Festpreis.
- **Davor**: Kosten aus dem Energie-Dashboard (Kosten ÷ Netzbezug der Stunde) → zuletzt bekannter Dashboard-Preis → Festpreis.

Ein neuer Wert der Entität gilt ab der Stunde, in der er gesetzt wird, bis zur nächsten Änderung. Änderst du eine `input_number` um 14:37 Uhr, rechnet die Integration ab 14 Uhr mit dem neuen Preis. Rückwirkende Preise lassen sich so nicht eintragen.

Hat die Entität keine Langzeitstatistik (z. B. `input_number`), liest die Integration ihren Zustandsverlauf. Den hebt der Recorder normalerweise nur 10 Tage auf. Deshalb merkt sich die Integration jeden verwendeten Preis in `.storage/pv_amortisation.<id>.prices` und nimmt für spätere Stunden ohne Verlauf den aktuellen Wert oder den zuletzt gemerkten. Der Festpreis gilt hier nur für Stunden, für die die Entität noch nie einen Wert hatte.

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

Beim ersten Start wertet die Integration die gesamte Statistik im Hintergrund aus, Monat für Monat. Jeder fertige Monat wird sofort gespeichert, und nach einem Abbruch macht der nächste Lauf dort weiter. Bis alles fertig ist, sind die Sensoren „nicht verfügbar“. Danach werden alle 30 Minuten nur die neu hinzugekommenen Stunden verarbeitet. Der Zwischenstand liegt in `.storage/pv_amortisation.<id>`.

Die Integration liest die Konfiguration des Energie-Dashboards über interne Home-Assistant-Funktionen. Ein HA-Update kann das ändern. Bei Fehlern bitte ein Issue mit Debug-Log öffnen.

## Entwicklung

```
python -m pytest tests
```
