# Entscheidungen zu PV Amortisation

Die Einträge beschreiben Vorgaben, keinen Nachweis der Umsetzung. Status: **gültig** (vom Inhaber beschlossen), **in Prüfung** (vom Agent ohne Freigabe umgesetzt, Inhaber hat am 19.12.2026 nachträgliche Prüfung beschlossen), **ersetzt**, **aufgehoben**.

## Grundsatzentscheidungen vom 19.12.2026 (Planungsgespräch)

Entscheider jeweils Projektinhaber, Status gültig.

| Fragestellung | Entscheidung | Auswirkung |
|---|---|---|
| Form | Eigene Integration mit Einrichtungsdialog, installierbar über HACS | – |
| Name | „PV Amortisation“, Domain `pv_amortisation` | – |
| Woher kommen die Energiemengen? | Aus dem Energie-Dashboard, Vergangenheit wird mitgerechnet | Abhängig von internen HA-Schnittstellen |
| Rechenmodell | Ersparnis = Eigenverbrauch × Strompreis + Einspeisung × Vergütung, verglichen mit den Anschaffungskosten | Wartung, Degradation, Finanzierung zurückgestellt |
| Strompreis | Festpreis, optional Preis-Sensor; Preisänderung gilt ab Zeitpunkt der Änderung | – |
| Eigene Preise | Preis-Sensor hat immer Vorrang, ab einem einstellbaren Datum; davor Kosten aus dem Energie-Dashboard | Ein Datum für Sensor und Festpreis |
| Preis-Sensor-Vergangenheit | Aus der Langzeitstatistik | – |
| Festpreis vor dem Datum | Füllt nur Lücken der Dashboard-Kosten | – |
| Fehlende Anfangsmonate | Optionales Feld „Ersparnis vor Statistikbeginn“ plus Inbetriebnahmedatum | – |
| Sensoren | Ersparnis gesamt, Amortisation %, Restbetrag, Prognose Amortisationsdatum, Ersparnis heute/Monat/Jahr | – |
| Batterie | Über das Energie-Dashboard mitrechnen | – |
| Aktualisierung | Einmal komplett, dann stündlich nur neue Stunden; Button „Neu berechnen“ | – |
| Erweiterungen der Anlage | Eine Instanz, Anschaffungskosten erhöhen | – |
| Preis-Eingabe | In ct/kWh, nur positive Werte | – |
| Preis-Entitäten | Auch `input_number` muss auswählbar sein | – |

## Arbeitsweise vom 19.12.2026

Entscheider Projektinhaber, Status gültig.

| Fragestellung | Entscheidung | Auswirkung |
|---|---|---|
| Regeln | Regeln von SkyRC MC3000 übernehmen (Kommunikation, Entscheidungen, Releases, Beginn der Programmierung) | [AGENTS.md](AGENTS.md) |
| Wo wird entwickelt? | Nur im öffentlichen Repo, je Aufgabe Branch und Pull Request | Regeln und Berichte sind öffentlich sichtbar |
| Prüfung | Zwei unabhängige Prüfer (technisch, funktional) je Änderung | Jede Änderung dauert länger |
| Releases | HACS bekommt nur vom Inhaber freigegebene Releases; Version, Changelog und Release nur mit ausdrücklicher Zustimmung | Bis zum ersten Release installiert HACS weiterhin den Stand von `main` |
| Regeln ohne Reviews | Der Inhaber gibt die Erstfassung der Arbeitsregeln (PR #1) direkt frei, ohne zwei Reviews | Einmalig für die Regeln, gilt nicht für Code |
| Texte in der Dokumentation | Werden mit dem Skill `humanizer:humanizer` überarbeitet | Gilt für README, CHANGELOG, Release-Notizen und `docs/` |
| Ohne Freigabe umgesetzte Stände 0.2.0–0.4.0 | Auf `main` behalten und nachträglich prüfen | Siehe Tabelle unten |

## Vom Agent ohne Freigabe umgesetzt – Status in Prüfung

| Version | Fragestellung | Umgesetzte Lösung | Auswirkung |
|---|---|---|---|
| 0.1.0–0.4.0 | Veröffentlichung | Direkt auf `main`, Versionen selbst vergeben | HACS hat jeden Stand sofort angeboten |
| 0.2.0 | Einrichtung blockiert | Berechnung der Historie im Hintergrund, Sensoren bis dahin „nicht verfügbar“ | Behebt „Invalid flow specified“ |
| 0.2.0 | Alte Einträge mit €/kWh | Automatische Umrechnung × 100 (Konfig-Version 2) | Betraf keinen echten Eintrag |
| 0.2.0 | Preis-Entität ohne Einheit | Werte ab 1 gelten als ct/kWh, kleinere als €/kWh | Annahme |
| 0.2.0 | Preis aus Zustandsverlauf | Wert zur Stundenmitte; Verlauf reicht so weit wie der Recorder (Standard 10 Tage), davor Festpreis | – |
| 0.3.0 | Einspeisevergütung erst ab Datum | Feld „Einspeisevergütung ab“, davor 0 ct unabhängig von allen Preisquellen | – |
| 0.4.0 | Eigenverbrauch mit Hausverbrauch | Optionaler Sensor: Eigenverbrauch = Hausverbrauch − Netzbezug | Neues Berechnungsverfahren |
| 0.4.0 | Fehlende Zählerwerte | Fehlt PV: PV = 0, nie negativ. Fehlt Haus- oder Netzwert: nur Einspeisung | Neues Berechnungsverfahren |

## Fortschreibung

Für jeden neuen wesentlichen Beschluss einen eigenen Eintrag ergänzen: Datum, Issue, Fragestellung, Entscheidung, Begründung, Auswirkung, Entscheider, Status. Bei Änderungen frühere Einträge erhalten und Status aktualisieren.
