<img src="docs/assets/logo-160.png" alt="" width="160">

# PV Amortisation für Home Assistant

[![HACS](https://img.shields.io/badge/HACS-Custom-0a6070.svg)](https://hacs.xyz)
[![Validierung](https://github.com/BeGiBue/Amortisationsrechner/actions/workflows/ci.yml/badge.svg)](https://github.com/BeGiBue/Amortisationsrechner/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/BeGiBue/Amortisationsrechner?color=0a6070)](https://github.com/BeGiBue/Amortisationsrechner/releases)

Berechnet, wie viel deine PV-Anlage schon eingespart hat und wann sie sich bezahlt macht. Alle Energiemengen kommen aus dem Energie-Dashboard von Home Assistant, auch die bereits aufgezeichnete Vergangenheit. Die Preise trägst du in der Integration ein.

## Installation

1. In HACS → Benutzerdefinierte Repositories → `https://github.com/BeGiBue/Amortisationsrechner` als Typ *Integration* hinzufügen.
2. „PV Amortisation“ installieren und Home Assistant neu starten.
3. Einstellungen → Geräte & Dienste → Integration hinzufügen → **PV Amortisation**.

Voraussetzung: Im Energie-Dashboard ist mindestens eine PV-Anlage eingetragen. Die Integration nutzt dort alle PV-Anlagen, Netzbezug und Einspeisung, Batterien und, wenn vorhanden, den Hausverbrauch. Steht ein Balkonkraftwerk im Dashboard, zählt sein Strom zur Ersparnis. Dann gehören auch seine Kosten in die Anschaffungskosten.

## Einstellungen

| Feld | Bedeutung |
|---|---|
| Anschaffungskosten | Gesamtkosten inkl. Batterie. Bei Erweiterungen den Betrag erhöhen. |
| Inbetriebnahme | Statistik vor diesem Tag wird ignoriert (optional). |
| Ersparnis vor Statistikbeginn | Ersparnis aus der Zeit, bevor HA Daten hatte, z. B. aus der Wechselrichter-App (optional). |
| Strompreis / Einspeisevergütung (Festpreis) | In ct/kWh. Strompreis mindestens 0,01, Vergütung ab 0. Gilt vor „Eigene Preise gelten ab“ und danach, solange die Preis-Entität noch keinen Wert hatte. |
| Strompreis-Entität / Vergütungs-Entität | Eigene Preise als `sensor`, `input_number` oder `number`, z. B. Tibber (optional). Einheit €/kWh, ct/kWh oder €/MWh; ohne Einheit gelten Werte ab 1 als ct/kWh. Ein neuer Wert gilt ab der Stunde seiner Änderung. |
| Eigene Preise gelten ab | Ab diesem Tag gelten die Preis-Entitäten, davor nur die Festpreise. Leer = ab Installation der Integration. |
| Einspeisevergütung ab | Vor diesem Tag wird Einspeisung mit 0 bewertet, z. B. bis zur Anmeldung beim Netzbetreiber. Leer = immer Vergütung. |

Alle Werte sind später unter *Konfigurieren* änderbar. Änderungen an Preisen oder Daten lösen eine komplette Neuberechnung aus.

## Rechnung

Pro Stunde:

```
Eigenverbrauch = Hausverbrauch − Netzbezug                                  (Hausverbrauch im Dashboard eingetragen)
Eigenverbrauch = PV − Einspeisung − Batterieladung + Batterieentladung    (sonst)
Ersparnis      = Eigenverbrauch × Strompreis + Einspeisung × Vergütung
```

Mit Hausverbrauch zählen nur Werte von der Wechselstromseite. Das ist genauer, wenn der Wechselrichter die PV-Erzeugung auf der Modulseite (DC) misst, wie viele Hybridwechselrichter. Den Eintrag „Hausverbrauch“ gibt es im Energie-Dashboard ab Home Assistant 2026.11. Der Zähler soll den gesamten Verbrauch im Haus in kWh zählen, ohne das Laden der Batterie. Fehlt der Eintrag, rechnet die Integration ohne Hinweis mit der PV-Formel. Ob der Hausverbrauch genutzt wird, zeigt das Attribut `preisquellen_stunden`: `self_house` muss größer als 0 sein. Für Stunden vor seiner ersten Statistik rechnet die Integration mit der PV-Formel und meldet das unter Einstellungen → Reparaturen.

Fehlt in der Statistik eine Stunde, schreibt Home Assistant deren Energie der nächsten vorhandenen Stunde zu. Die Integration rechnet deshalb ohne Sonderregel weiter. Eine einzelne Stunde kann dann negativ sein, die Tagessumme stimmt. Wie viele Stunden mit welcher Formel gerechnet wurden, steht im Attribut `preisquellen_stunden` (`self_house`, `self_pv`).

Welcher Preis gilt:

Vor „Eigene Preise gelten ab“ gilt der Festpreis. Ab diesem Tag gilt die Preis-Entität: ihr Stundenmittel aus der Langzeitstatistik, sonst ihr Zustandsverlauf, sonst ein gemerkter Preis (siehe unten). Kosten aus dem Energie-Dashboard nutzt die Integration nicht.

Ein neuer Wert der Entität gilt ab der Stunde, in der er gesetzt wird, bis zur nächsten Änderung. Änderst du eine `input_number` um 14:37 Uhr, rechnet die Integration ab 14 Uhr mit dem neuen Preis. Rückwirkende Preise lassen sich so nicht eintragen.

Hat die Entität keine Langzeitstatistik (z. B. `input_number`), liest die Integration ihren Zustandsverlauf. Den hebt der Recorder normalerweise nur 10 Tage auf. Deshalb merkt sich die Integration Preise aus dem Verlauf in `.storage/pv_amortisation.<id>.prices` und nimmt für spätere Stunden ohne Verlauf den aktuellen Wert oder den zuletzt gemerkten. Preise mit Langzeitstatistik behält Home Assistant selbst. Der Festpreis gilt nur für Stunden, für die die Integration keinen Wert der Entität kennt, etwa Stunden vor dem ersten Update auf 0.5.0, deren Verlauf der Recorder schon gelöscht hat. Wechselst du die Preis-Entität, gelten für alte Stunden die gemerkten Preise weiter. Beim Entfernen der Integration werden ihre Dateien gelöscht.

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

## Lizenz

[AGPL-3.0-only](LICENSE)
