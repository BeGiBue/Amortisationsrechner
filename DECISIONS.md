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
| Eigene Preise | Preis-Sensor hat immer Vorrang, ab einem einstellbaren Datum; davor Kosten aus dem Energie-Dashboard | **Ersetzt** am 19.12.2026: davor Festpreis |
| Preis-Sensor-Vergangenheit | Aus der Langzeitstatistik | – |
| Festpreis vor dem Datum | Füllt nur Lücken der Dashboard-Kosten | **Ersetzt** am 19.12.2026: keine Dashboard-Kosten mehr |
| Fehlende Anfangsmonate | Optionales Feld „Ersparnis vor Statistikbeginn“ plus Inbetriebnahmedatum | – |
| Sensoren | Ersparnis gesamt, Amortisation %, Restbetrag, Prognose Amortisationsdatum, Ersparnis heute/Monat/Jahr | – |
| Batterie | Über das Energie-Dashboard mitrechnen | – |
| Aktualisierung | Einmal komplett, dann stündlich nur neue Stunden; Button „Neu berechnen“ | **Ersetzt** durch #6: letzte 3 Tage werden erneut gelesen |
| Erweiterungen der Anlage | Eine Instanz, Anschaffungskosten erhöhen | – |
| Preis-Eingabe | In ct/kWh, nur positive Werte | **Ersetzt** am 19.12.2026: Strompreis ab 0,01 ct, Vergütung ab 0 |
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
| 0.2.0 | Preis aus Zustandsverlauf | Wert zur Stundenmitte; Verlauf reicht so weit wie der Recorder (Standard 10 Tage), davor Festpreis | **Ersetzt** durch #2: Wert am Ende der Stunde, Preisgedächtnis |
| 0.3.0 | Einspeisevergütung erst ab Datum | Feld „Einspeisevergütung ab“, davor 0 ct unabhängig von allen Preisquellen | – |
| 0.4.0 | Eigenverbrauch mit Hausverbrauch | Optionaler Sensor: Eigenverbrauch = Hausverbrauch − Netzbezug | **Ersetzt** durch #2: Hausverbrauch aus dem Energie-Dashboard |
| 0.4.0 | Fehlende Zählerwerte | Fehlt PV: PV = 0, nie negativ. Fehlt Haus- oder Netzwert: nur Einspeisung | **Aufgehoben** am 19.12.2026, ersetzt durch #2 |

## Einträge ab 19.12.2026 (nach den Prüfungen von 0.4.0)

Entscheider jeweils Projektinhaber, Status gültig, Bezug Issue #2.

| Fragestellung | Entscheidung | Begründung | Auswirkung |
|---|---|---|---|
| Doppelzählung nach Fehler | Beheben: jeder fertige Monatsblock wird gespeichert, der nächste Versuch setzt dort fort | Technische Prüfung: 337 € statt 211 € im Test | Danach keine stillen Überhöhungen |
| Fehlende Zählerwerte | Lückenschutz entfernen, normal rechnen | HA schlägt die Energie einer fehlenden Stunde der nächsten zu; der Schutz zählte zu viel | Einzelne Stunden können negativ sein, Summen stimmen |
| Preise aus Entitäten ohne Statistik | Die Integration merkt sich jeden gelesenen Preis und nutzt ihn bei Neuberechnung | Beschluss „Preisänderung gilt ab Zeitpunkt der Änderung“ auch für `input_number` | Eigene Speicherdatei, wenige hundert KB pro Jahr; Preise vor dem Update sind nur so weit vorhanden wie der Recorder-Verlauf |
| Preisänderung über `input_number` | Ein neuer Wert gilt ab der Stunde seiner Änderung bis zur nächsten Änderung, auch nach gelöschtem Recorder-Verlauf; Festpreis nur, wenn die Entität nie einen Wert hatte | Funktionale Prüfung von #3 (B1): unveränderter Preis fiel nach 10 Tagen auf den Festpreis zurück | Rückwirkende Preise nicht möglich; Wert am Ende der Stunde zählt. **Teilweise ersetzt** durch #13: ab der Viertelstunde |
| Balkonkraftwerk | Gehört zur Amortisation, seine Kosten kommen in die Anschaffungskosten | Es ist im Energie-Dashboard als PV eingetragen und steckt im Hausverbrauch | Keine Codeänderung |
| Rechenweg beim Inhaber | Hausverbrauch − Netzbezug (Hausverbrauch aus dem Energie-Dashboard, siehe unten) | Der PV-Zähler des GoodWe misst vermutlich DC, Wandlungsverluste würden sonst als Ersparnis zählen | README erklärt den Unterschied |
| Hausverbrauch-Sensor | Hilfetext (kWh, ohne Batterieladung, Balkonkraftwerk je nach Anschaffung); Meldung unter Reparaturen und PV-Formel für Stunden vor seiner ersten Statistik | Sonst stimmen die Werte still nicht | Feld und Hilfetext durch „Energie aus dem Dashboard“ ersetzt; Meldung und PV-Formel bleiben |
| Festpreise | Mindestens 0,01 ct/kWh | Beschluss „nur positive Werte“, 0 führte zu zu niedrigen Werten | **Ersetzt**: Vergütung ab 0 (siehe unten) |
| Energiewerte | Alle Energiewerte aus dem Energie-Dashboard: PV (alle Anlagen inkl. Balkonkraftwerk), Batterie, Netzbezug, Einspeisung, Hausverbrauch. Feld „Hausverbrauch-Sensor“ entfällt | Im Dashboard ist alles richtig angelegt, keine doppelte Pflege | Hausverbrauch nur in neueren HA-Versionen, sonst PV-Formel |
| Preise | Keine Preise aus dem Energie-Dashboard. „Eigene Preise gelten ab“ bleibt: davor Festpreis, danach Preis-Entität, sonst Festpreis (**teilweise ersetzt** durch #6: Davor gilt eine früher gewählte Entität) | Ersetzt „davor Kosten aus dem Energie-Dashboard“ vom Planungsgespräch | – |
| Hinweis unter Reparaturen | Schließbarer Hinweis „Das ist normal, du musst nichts tun“, mit Name und Datum in der Sprache des Nutzers; neu bei anderem Zähler; gelöscht beim Entfernen der Integration | Beide Prüfungen von #3: Meldung verschwand nie und klang nach Fehler | – |
| Alte Rechenstände | Stände aus 0.4.0 oder älter werden immer einmal neu gerechnet | Fehler aus 0.4.0 sollen bei allen Nutzern verschwinden | Einmal kurz „nicht verfügbar“ |
| Preisdatei | Absturzsicher schreiben; keine Preise aus der Langzeitstatistik und keine vor „Eigene Preise gelten ab“ merken | Technische Prüfung von #3 | Kleinere Datei. **Teilweise ersetzt** durch #6: Preise aus der Langzeitstatistik werden gemerkt |
| Statistikbeginn Hausverbrauch | Nur bei Neuberechnung oder anderem Zähler abfragen | Technische Prüfung von #3 | Weniger Datenbankabfragen |
| Festpreise (ersetzt Eintrag oben) | Strompreis mindestens 0,01 ct, Einspeisevergütung ab 0 ct | Ohne Vergütung muss 0 möglich sein | – |
| Eigenentscheidungen in #3 | Bestätigt: einmalige Neuberechnung nach dem Update, Preisgedächtnis dauerhaft und je Preisart, Wert am Ende der Stunde, erste Statistik-Stunde des Hausverbrauchs mit PV-Formel | – | – |
| Speicherdateien | Beim Entfernen der Integration werden Rechenstand und Preisdatei gelöscht | Entscheidung 19.12.2026 | – |
| Release | Version 0.5.0 nach Abschluss der Prüfung veröffentlichen | Entscheidung 19.12.2026 | Erstes GitHub-Release; HACS bietet danach Releases an |

## Einträge ab 23.12.2026 (nach dem Review von 0.5.0)

Entscheider jeweils Projektinhaber, Status gültig, soweit nicht anders angegeben.

| Issue | Fragestellung | Entscheidung | Begründung | Auswirkung |
|---|---|---|---|---|
| #5 | Reihenfolge nach dem Review | Erst 0.5.1 mit Fehlerbehebungen (HA 2027.1, Absturz bei kleiner Ersparnis, falsch gelesene Preise), danach 0.6.0 | HA 2027.1 erscheint voraussichtlich am 6. Januar | Zwei Updates |
| #5 | Nur die Einheit einer Preis-Entität wird berichtigt | Gilt rückwirkend, auch für die Stunden davor | Gleiche Zahl mit anderer Einheit schien ein sicheres Zeichen für ein Versehen | **Ersetzt** am selben Tag, siehe nächste Zeile |
| #5, #6 | Nur die Einheit einer Preis-Entität wird berichtigt | Gilt ab der Stunde der Korrektur. Alte Stunden berichtigt der Nutzer ab 0.6.0 mit „gemerkte Preise verwerfen“ (**ersetzt**, siehe „Falsche alte Preise berichtigen“) | Ein Versehen lässt sich nicht sicher erkennen, richtige alte Preise wurden in Tests verfälscht | Stunden davor behalten in 0.5.1 den falschen Preis |
| #5 | Fehlende Einheit einer Preis-Entität, Beginn der Berechnung | Letzte bekannte Einheit verwenden; nach einem Neustart erst rechnen, wenn HA vollständig gestartet ist | Vom Agent vorgeschlagen, mit der Freigabe von 0.5.1 übernommen | Reste im laufenden Betrieb folgen in 0.6.0 |
| #5 | Release | 0.5.1 zusammenführen und veröffentlichen | Freigabe vom 23.12.2026 | – |
| – | Berichte an den Inhaber | Kurz halten; bei Prüfungen und Fehlern nur nennen, was nicht funktioniert | Wunsch des Inhabers | [AGENTS.md](AGENTS.md) |
| #6 | Neuer Festpreis oder andere Preis-Entität | Bereits berechnete Stunden behalten ihren Preis, auch nach „Neu berechnen“; Funktion „gemerkte Preise verwerfen“ für Korrekturen (**ersetzt**, siehe „Falsche alte Preise berichtigen“) | Beschluss „Preisänderung gilt ab Zeitpunkt der Änderung“ | Größere Preisdatei; Umsetzung in 0.6.0 |
| #6 | Zähler mit fehlenden Daten | Hinweis bei später gestartetem Netzzähler, letzte 3 Tage immer neu rechnen, Hinweis nach 24 Stunden ohne Werte | Die Ersparnis war in Tests ohne Hinweis falsch | Umsetzung in 0.6.0 |
| #6 | Prognose im ersten Jahr | „Voraussichtlich amortisiert am“ mit Attribut „vorläufig“, bis 365 Tage Daten da sind | Mit Winterwerten springt das Datum um Jahre | Umsetzung in 0.6.0 |
| #8 | Automatisches Release | Workflow wie bei SkyRC MC3000: neue Version auf `main` wird nach bestandenen Prüfungen veröffentlicht, Tag mit `v` | Wunsch des Inhabers vom 23.12.2026 | Jedes Zusammenführen veröffentlicht die Version auf `main`, wenn es zu ihr noch kein Release gibt. HACS installiert nur noch Releases |
| #8 | Lizenz | AGPL-3.0-only wie SkyRC MC3000 | Wunsch des Inhabers vom 23.12.2026 | Wer eine geänderte Fassung weitergibt oder über ein Netz anbietet, muss deren Quellcode offenlegen |
| #8 | Icon | Solarmodul mit aufgehender Sonne nach dem Brand Book; die hellen Felder füllen das Modul wie ein Fortschrittsbalken | Wunsch „passend zu meinem Brand Repo“; Motiv vom Agent entworfen | Vom Inhaber freigegeben mit dem Zusammenführen von #9 |
| #8 | `main` in HACS | Ausblenden (`hide_default_branch`) | HACS lädt die ZIP-Datei aus einem Release, für `main` gibt es keine; Zustimmung des Inhabers vom 23.12.2026 | HACS bietet nur Releases an |
| #6 | Falsche alte Preise berichtigen | Preis für einen Zeitraum eintragen (von, bis, ct/kWh). Vorrang vor allem anderen, löschbar. **Ersetzt** „gemerkte Preise verwerfen“ | Nach dem Verwerfen fehlte bei falscher Einheit der richtige Preis | Neues Menü unter „Konfigurieren“ |
| #6 | Unglaubwürdig hohe Preise einer Entität | Über 200 ct/kWh weiter damit rechnen und einen Hinweis zeigen | Entscheidung vom 23.12.2026 | Ersparnis kann bis zur Korrektur falsch sein |
| #6 | Versionen der GitHub-Bausteine | Beweglich lassen wie bei SkyRC MC3000 | Entscheidung vom 23.12.2026 | Eine fremde Änderung kann ein Release blockieren |
| #6 | Beginn einer neuen Preis-Entität | Ab der Auswahl. Ab „Eigene Preise gelten ab“, wenn es die erste Entität ist oder das Datum geändert wird. Davor gilt weiter die vorherige Entität | Vom Agent vorgeschlagen; sonst wäre das Datum für neue Entitäten wirkungslos | Freigegeben mit dem Zusammenführen von #10. **Teilweise ersetzt** durch #13: je ein Datum für Strompreis und Vergütung |
| #6 | Preisgedächtnis | Auch Preise aus der Langzeitstatistik merken, Datei bei unveränderten Preisen höchstens täglich schreiben. **Ersetzt** „keine Preise aus der Langzeitstatistik merken“ | Vom Agent vorgeschlagen; alte Preise bleiben nur so erhalten, wenn die alte Entität gelöscht wird | Etwa 0,2 MB pro Jahr und Entität; Freigegeben mit dem Zusammenführen von #10. Dateiform **ersetzt** durch #13 |
| #6 | Schutz der berechneten Ersparnis | Eigenverbrauch und Einspeisung je Stunde in eigener Datei speichern. Preise werden darauf angewendet, „Neu berechnen“ liest alles neu | Beide Prüfungen von 0.6.0: Nach Zählertausch, Umbenennen oder Datenbankverlust ging alte Ersparnis verloren | Etwa 0,3 MB pro Jahr; nach einem Absturz fehlt höchstens der letzte Tag, wenn auch die Datenbank verloren ist. Nach einem Zählertausch wird beim nächsten Einlesen gesichert, also nach höchstens 30 Minuten. „Neu berechnen“ und Dateiform **ersetzt** durch #13 |
| #11 | Börsenpreis im Bezug | Mehrwertsteuer in % auf den Preis der Entität, dazu Aufschläge in ct/kWh (brutto), auch mehrere, je Uhrzeit und mit optionalem Zeitraum im Jahr. Grundpreis zählt nicht | Entscheidung vom 23.12.2026: dynamische Tarife allgemein unterstützen | Gilt nur für Stunden mit Preis-Entität |
| #11 | Direktvermarktung | Marktprämie je Monat eintragen, Abzug in ct/kWh, monatliche Gebühr anteilig je Tag | Entscheidung vom 23.12.2026 | Die Prämie fehlt, bis sie eingetragen ist |
| #11 | Einzelheiten der Einträge | Zeitraum im Jahr als Auswahl von Monaten. Jeder Eintrag hat einen Beginn und kann rückwirkend gelten. Nur Stunden mit einer Preis-Entität, die den Börsenpreis liefert, die Gebühr immer. Beim Wechsel fragt die Integration, ob die neue Entität Börsen- oder Endpreise liefert, und merkt sich das je Entität | Vom Agent vorgeschlagen | Freigabe mit dem Zusammenführen von #12 |
| #11 | Fertigen Preis anzeigen | Zwei Diagnose-Sensoren mit Strompreis und Vergütung der letzten gerechneten Stunde | Zustimmung des Inhabers vom 23.12.2026; Form als Sensor vom Agent gewählt | Zwei Entitäten mehr, Tippfehler fallen sofort auf |
| #11 | Viertelstunden | Börsenpreise je Viertelstunde rechnen, in eigener Version 0.8.0 | Entscheidung vom 23.12.2026, Aufteilung mit Freigabe von 0.7.0 | Nur für neue Daten. Bis dahin gilt das Stundenmittel |
| #11 | Speicherbedarf | Festplatte ist unkritisch, der Arbeitsspeicher soll klein bleiben | Vorgabe vom 23.12.2026 | Viertelstunden nur für die letzten Tage im Arbeitsspeicher halten |
| #13 | Neu berechnen | Ein Tag wird nur ersetzt, wenn alle Zähler aus dem Energie-Dashboard für ihn noch Werte haben. Neu beginnen nur durch Entfernen und Neueinrichten. **Ersetzt** „Neu berechnen liest alles neu“ | Wunsch des Inhabers: kein Datenverlust | Freigabe von 0.8.0 am 30.12.2026 |
| #13 | Ersparnis nach Datumsauswahl | Ersparnis je Stunde als eigene Statistik in Home Assistant, auch vor der Installation, bei Preisänderungen berichtigt | Wunsch des Inhabers, Karten an die Datumsauswahl des Energie-Dashboards zu koppeln | Freigabe von 0.8.0 am 30.12.2026 |
| #13 | Beginn der Preis-Entitäten | Je ein Datum für Strompreis und Vergütung, das bisherige gilt für beide | Beide beginnen oft an verschiedenen Tagen | Freigabe von 0.8.0 am 30.12.2026 |
| #13 | Börsenpreis oder Endpreis | Antwort auch für früher gewählte Entitäten änderbar | Bisher ging das nur für die aktuelle | Freigabe von 0.8.0 am 30.12.2026 |
| #13 | Speicherung | Energiewerte und gemerkte Preise in einer SQLite-Datei statt in zwei JSON-Dateien. Die alten Dateien bleiben für den Rückweg liegen | Vom Agent gewählt, um die Vorgabe zum Arbeitsspeicher zu erfüllen | Etwa 1,5 statt über 20 MB Arbeitsspeicher bei 10 Jahren; Freigabe mit dem Zusammenführen offen |
| #13 | Einzelheiten der Statistik | Kennung `pv_amortisation:savings`, ohne „Ersparnis vor Statistikbeginn“. Monatsgebühr in der ersten Stunde des Tages. Wird beim Entfernen der Integration gelöscht | Vom Agent gewählt | Freigabe mit dem Zusammenführen offen |
| #13 | Viertelstunden, Einzelheiten | Nur mit Preis-Entität und nur, wenn die 5-Minuten-Werte aller Zähler zur Stunde passen, sonst Stundenwert. Festpreis und Wechsel der Entität gelten weiter ab der vollen Stunde | Vom Agent gewählt | Freigabe mit dem Zusammenführen offen |
| #13 | Neu berechnen, Lücken | Fehlen einem Zähler weniger als 24 Stunden am Stück, gilt der Tag trotzdem als vollständig | Vom Agent gewählt; sonst bliebe der Knopf bei nachts abgeschalteten Sensoren wirkungslos | Stand ein Ersatzzähler für weniger als 24 Stunden im Dashboard, fehlen seine Werte nach „Neu berechnen“; Freigabe mit dem Zusammenführen offen |
| #13 | Verlust der Datenbank, Rückkehr von 0.7.0 | Nach einem Verlust gelten die gespeicherten Tageswerte weiter, wo die neu gelesenen abweichen. Nach einer Zeit mit 0.7.0 werden deren Werte und Preise übernommen | Vom Agent gewählt nach den Prüfungen, damit keine Ersparnis verloren geht | Spätere Preiskorrekturen wirken auf diese festen Tage nicht; Freigabe mit dem Zusammenführen offen |
| #13 | Älteste Version von Home Assistant | 2024.12 bleibt, dort laufen jetzt auch die automatischen Tests | Alle Tests bestanden mit 2024.12.0 | – |

## Fortschreibung

Für jeden neuen wesentlichen Beschluss einen eigenen Eintrag ergänzen: Datum, Issue, Fragestellung, Entscheidung, Begründung, Auswirkung, Entscheider, Status. Bei Änderungen frühere Einträge erhalten und Status aktualisieren.
