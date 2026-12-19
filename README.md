# PV Amortisation für Home Assistant

Berechnet, wie viel deine PV-Anlage schon eingespart hat und wann sie sich bezahlt macht. Die Energiemengen kommen direkt aus dem **Energie-Dashboard** von Home Assistant, inklusive der bereits aufgezeichneten Vergangenheit.

## Installation

1. In HACS → Benutzerdefinierte Repositories → `https://github.com/BeGiBue/Ammortisationsrechner` als Typ *Integration* hinzufügen.
2. „PV Amortisation“ installieren und Home Assistant neu starten.
3. Einstellungen → Geräte & Dienste → Integration hinzufügen → **PV Amortisation**.

Voraussetzung: Im Energie-Dashboard ist eine PV-Anlage eingetragen (Netz und Batterie, falls vorhanden, ebenfalls).

## Einstellungen

| Feld | Bedeutung |
|---|---|
| Anschaffungskosten | Gesamtkosten inkl. Batterie. Bei Erweiterungen einfach erhöhen. |
| Inbetriebnahme | Statistik vor diesem Tag wird ignoriert (optional). |
| Ersparnis vor Statistikbeginn | Ersparnis aus der Zeit, bevor HA Daten hatte, z. B. aus der Wechselrichter-App (optional). |
| Strompreis / Einspeisevergütung (Festpreis) | Rückfallwert in €/kWh. |
| Strompreis-Sensor / Vergütungs-Sensor | Eigene Preise, z. B. Tibber oder Template (optional). €/kWh, ct/kWh oder €/MWh. |
| Eigene Preise gelten ab | Ab diesem Tag gelten deine eigenen Preise. Leer = ab Installation der Integration. |

Alle Werte sind später unter *Konfigurieren* änderbar. Änderungen an Preisen oder Daten lösen eine komplette Neuberechnung aus.

## Rechnung

Pro Stunde:

```
Eigenverbrauch = PV − Einspeisung − Batterieladung + Batterieentladung
Ersparnis      = Eigenverbrauch × Strompreis + Einspeisung × Vergütung
```

Welcher Preis gilt:

- **Ab „Eigene Preise gelten ab“**: Preis-Sensor (Stundenmittel aus der Langzeitstatistik) → Festpreis.
- **Davor**: Kosten aus dem Energie-Dashboard (Kosten ÷ Netzbezug der Stunde) → zuletzt bekannter Dashboard-Preis → Festpreis.

Damit ein Preis-Sensor auch für vergangene Stunden zählt, braucht er `state_class: measurement`. Ohne das wird für die Vergangenheit der Festpreis verwendet (Hinweis im Log).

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

Beim ersten Start wird die gesamte Statistik einmal ausgewertet (in Monatsblöcken), danach alle 30 Minuten nur die neu hinzugekommenen Stunden. Der Zwischenstand liegt in `.storage/pv_amortisation.<id>`.

Die Integration liest die Konfiguration des Energie-Dashboards über interne Home-Assistant-Funktionen. Ein HA-Update kann das ändern. Bei Fehlern bitte ein Issue mit Debug-Log öffnen.

## Entwicklung

```
python -m pytest tests
```
