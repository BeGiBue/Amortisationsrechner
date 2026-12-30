# Changelog

## 0.8.0

Nach dem Update werden alle Stunden einmal neu bewertet. Bis dahin zeigen die Sensoren die alten Werte.

- „Neu berechnen“ löscht keine alte Ersparnis mehr. Ein Tag wird nur ersetzt, wenn alle Zähler aus dem Energie-Dashboard für ihn noch Werte haben. Eine Ausnahme: Hast du eine PV-Anlage oder Batterie ersatzlos aus dem Dashboard entfernt, fehlt danach ihr Anteil auch in der Vergangenheit.
- Die Ersparnis je Stunde steht jetzt als Statistik `pv_amortisation:savings` in Home Assistant, auch für die Zeit vor der Installation. Karten können damit der Datumsauswahl des Energie-Dashboards folgen. Ein Beispiel steht in der README.
- Mit einer Preis-Entität rechnet die Integration je Viertelstunde. Ein geänderter `input_number` gilt damit ab der Viertelstunde der Änderung. Das betrifft neue Stunden und nach dem Update die letzten 3 Tage, nach „Neu berechnen“ etwa die letzten 10. Für ältere bleibt das Stundenmittel.
- Der Beginn der Preis-Entität lässt sich für Strompreis und Vergütung getrennt einstellen. Dein bisheriges Datum gilt nach dem Update für beide. Hast du noch keine Vergütungs-Entität, steht es trotzdem im Feld. Wählst du später eine, trage dort ihren ersten Tag ein, sonst gilt sie rückwirkend.
- Unter „Börsenpreis oder Endpreis?“ kannst du die Antwort auch für früher gewählte Entitäten ändern.
- Stellst du das Dashboard erst am Tag nach einem Zählertausch um, bleiben die Werte des alten Zählers erhalten. Bisher konnte ein Teil des Tauschtags verloren gehen.
- Die Integration braucht weniger Arbeitsspeicher. Energiewerte und gemerkte Preise liegen in einer Datenbankdatei und werden nur abschnittsweise geladen.

Zurück zu 0.7.0 geht. Die alten Dateien bleiben dafür liegen, enthalten aber nur den Stand vor dem Update. Die Stunden seitdem liest 0.7.0 aus der Statistik von Home Assistant nach. Die neue Statistik bleibt dann stehen und wird nicht mehr fortgeschrieben. Aktualisierst du später wieder, übernimmt 0.8.0 die Werte und Preise aus der Zwischenzeit. Hast du in 0.7.0 die Einstellungen gespeichert, trage „Vergütungs-Entität gilt ab“ neu ein.

## 0.7.0

Börsenpreise für Bezug und Einspeisung. Nutzt du einen Festpreis oder liefert deine Preis-Entität schon den Endpreis, ändert sich für dich nichts.

- Unter Konfigurieren → „Börsenpreis: Aufschläge, Marktprämie, Gebühren“ ergänzt du den Preis deiner Entität um Mehrwertsteuer und Aufschläge beim Bezug. Aufschläge können auf Uhrzeiten und Monate beschränkt sein, zum Beispiel für zeitvariable Netzentgelte.
- Für die Direktvermarktung kannst du die Marktprämie je Monat, einen Abzug je kWh und eine monatliche Gebühr eintragen.
- Jeder Eintrag hat einen Beginn und wirkt auf Wunsch auch rückwirkend.
- Wechselst du die Preis-Entität, fragt die Integration, ob die neue den Börsenpreis oder schon den Endpreis liefert.
- Zwei neue Sensoren unter „Diagnose“ zeigen den fertigen Strompreis und die fertige Vergütung der letzten gerechneten Stunde.
- Gerechnet wird weiter mit dem Mittel der Stunde. An der Börse gelten Viertelstundenpreise, deshalb kann das Ergebnis etwas von deiner Abrechnung abweichen.

Nach dem Update werden alle Stunden einmal neu bewertet. Zurück zu 0.6.0 geht, die neuen Einträge rechnet 0.6.0 aber nicht mit. Speicherst du dort die Einstellungen, gehen sie verloren.

## 0.6.0

Nach dem Update liest die Integration einmal alle Stunden neu ein. Bis dahin zeigen die Sensoren die alten Werte.

Zwei Dinge kann das Update nicht wissen:

- Hast du schon einmal einen Zähler im Energie-Dashboard getauscht, können sich alte Werte ändern. Notiere vorher „Ersparnis gesamt“ und vergleiche danach. Fehlt etwas, zähle die Differenz bei „Ersparnis vor Statistikbeginn“ dazu.
- Hast du schon einmal den Festpreis geändert, gilt der letzte bisher für die ganze Zeit. Trage frühere Preise als Zeitraum ein. Tage, für die Home Assistant keine Statistik mehr hat, behalten aber ihren alten Betrag.

Zurück zu 0.5.1 geht. Eingetragene Zeiträume, alte Festpreise und früher gewählte Preis-Entitäten rechnet 0.5.1 aber nicht mit. Aktualisierst du danach wieder auf 0.6.0, sind alte Festpreise und die Zuordnung früherer Entitäten verloren.

### Preise

- Ein neuer Festpreis oder eine andere Preis-Entität gilt ab der Änderung. Ältere Stunden behalten ihren Preis, auch nach „Neu berechnen“. Bisher galt ein neuer Festpreis rückwirkend.
- Wählst du eine neue Preis-Entität und zugleich ein neues Datum bei „Eigene Preise gelten ab“, gilt sie ab diesem Tag. Davor gelten die Preise der alten Entität.
- Unter Konfigurieren kannst du einen Preis für einen Zeitraum eintragen, zum Beispiel nach einem Tippfehler oder einer falschen Einheit. Er hat Vorrang vor allen anderen Preisen und lässt sich wieder löschen.
- Liefert eine Preis-Entität mehr als 200 ct/kWh, erscheint ein Hinweis unter Einstellungen → Reparaturen. Gerechnet wird trotzdem damit.
- Fehlt einer Preis-Entität zeitweise die Einheit, gilt auch im laufenden Betrieb die letzte bekannte.

### Zähler

- Die Integration speichert Eigenverbrauch und Einspeisung je Stunde selbst (etwa 0,3 MB pro Jahr). Ein getauschter oder umbenannter Zähler oder eine neue Datenbank löscht die alte Ersparnis nicht mehr. Nur „Neu berechnen“ liest alles neu.
- Werte, die bis zu 3 Tage verspätet ankommen, zählen jetzt mit. Bei späteren hilft „Neu berechnen“, außer du hast schon einen Zähler getauscht oder eine neue Datenbank: Dann geht dabei alte Ersparnis verloren.
- Neue Hinweise unter Reparaturen: Ein Zähler liefert seit 24 Stunden keine Werte, oder Einspeisung oder Netzbezug haben später Statistik als die PV-Anlage.

### Sensoren

- „Amortisiert am“ heißt jetzt „Voraussichtlich amortisiert am“. Die Entitäts-ID bleibt bei bestehenden Installationen gleich. Das Attribut `vorlaeufig` steht auf `true`, bis 365 Tage Daten vorliegen.
- Die Zeiten in den Attributen von „Ersparnis gesamt“ stehen jetzt in Ortszeit.

### Sonstiges

- „Konfigurieren“ öffnet zuerst ein Menü. Die bisherigen Felder stehen unter „Einstellungen ändern“.
- Die Preisdatei wird bei unveränderten Preisen höchstens einmal am Tag geschrieben. Das schont SD-Karten.
- Entfernst du die Integration während einer Berechnung, bleiben keine Dateien mehr zurück.

## 0.5.1

Fehlerbehebungen. Installiere diese Version, bevor du auf Home Assistant 2027.1 aktualisierst. Läuft 2027.1 schon, holt 0.5.1 die fehlenden Stunden nach.

- Home Assistant 2027.1 speichert das Energie-Dashboard in einem neuen Format. Version 0.5.0 findet darin keine PV-Anlage, und alle Sensoren sind „nicht verfügbar“. Die Integration liest jetzt das alte und das neue Format.
- Bei sehr kleiner Ersparnis, etwa in den ersten Stunden einer neuen Anlage, lag das Amortisationsdatum hinter dem Jahr 9999. Dadurch fielen alle Sensoren aus, und nach einem Neustart ließ sich die Integration nicht mehr laden. „Amortisiert am“ zeigt in diesem Fall jetzt „unbekannt“, die anderen Sensoren arbeiten weiter.
- Hat eine Preis-Entität ihre Einheit gewechselt, zum Beispiel von €/kWh auf ct/kWh, konnten ihre Preise viel zu hoch oder zu niedrig gelesen werden. Jetzt wird jeder Wert mit seiner eigenen Einheit umgerechnet. War das bei dir der Fall, drücke „Neu berechnen“. Das berichtigt die Stunden, die der Recorder noch gespeichert hat, normalerweise die letzten 10 Tage.
- War die Einheit selbst falsch eingetragen (28 €/kWh statt 28 ct/kWh), gilt die Korrektur ab der Stunde, in der du sie änderst. Die Stunden davor behalten den falschen Preis.
- Fehlt die Einheit einer Preis-Entität zeitweise, gilt nach „Neu berechnen“ die letzte bekannte. Im laufenden Betrieb können Preise in €/MWh oder unter 1 ct/kWh für diese Stunden noch falsch gelesen werden.
- Nach einem Neustart rechnet die Integration erst, wenn Home Assistant vollständig gestartet ist.
- Ungültige Preise wie `nan` überspringt die Integration. Es gilt der Preis davor.
- Eine beschädigte Speicherdatei verhindert den Start nicht mehr. Die Integration rechnet dann neu und schreibt eine Warnung ins Protokoll. Gültige gemerkte Preise bleiben erhalten.
- Die Integration hat ein eigenes Icon (sichtbar ab Home Assistant 2026.3) und steht unter der Lizenz AGPL-3.0-only.

## 0.5.0

Erstes Release. Die Stände 0.1.0 bis 0.4.0 waren ungeprüfte Entwicklungsstände.

### Wenn du von 0.4.0 aktualisierst

- Nach dem Update rechnet die Integration einmal die ganze Historie neu. Die Sensoren sind dabei einige Minuten „nicht verfügbar“. Werte, die 0.4.0 zu hoch berechnet hat, verschwinden dabei.
- Das Feld „Hausverbrauch-Sensor“ gibt es nicht mehr. Der Hausverbrauch kommt jetzt aus dem Energie-Dashboard (Eintrag „Hausverbrauch“, ab Home Assistant 2026.11). Hattest du dort einen anderen Zähler gewählt als im Dashboard, ändern sich die Werte. Ob der Hausverbrauch genutzt wird, zeigt das Attribut `preisquellen_stunden` am Sensor „Ersparnis gesamt“: `self_house` muss größer als 0 sein.
- Kosten aus dem Energie-Dashboard nutzt die Integration nicht mehr. Vor „Eigene Preise gelten ab“ gilt der Festpreis. Prüfe deshalb, ob deine Festpreise stimmen.
- Ein Strompreis von 0 ct lässt sich nicht mehr speichern. Steht bei dir 0, rechnet die Integration damit weiter, bis du die Optionen das nächste Mal speicherst.

### Rechnung

- Alle Energiewerte kommen aus dem Energie-Dashboard: PV-Anlagen, Batterie, Netzbezug, Einspeisung und Hausverbrauch. Mit Hausverbrauch gilt Eigenverbrauch = Hausverbrauch − Netzbezug, sonst PV − Einspeisung − Batterieladung + Batterieentladung.
- Hat der Hausverbrauch erst später Statistik als die PV-Anlage, rechnet die Integration davor mit der PV-Formel und zeigt unter Einstellungen → Reparaturen einen Hinweis. Du musst nichts tun und kannst ihn mit „Ignorieren“ ausblenden.
- Fehlt in der Statistik eine Stunde, gleicht Home Assistant das über die nächste Stunde aus. Die Integration rechnet ohne Sonderregel weiter, die Summen stimmen.
- Bricht die Berechnung der Historie ab, zählt der nächste Versuch nichts doppelt. Jeder fertige Monat wird sofort gespeichert.

### Preise

- Ändert sich der Wert einer Preis-Entität, etwa einer `input_number`, gilt der neue Preis ab der Stunde der Änderung bis zur nächsten. Das bleibt auch nach „Neu berechnen“ so.
- Die Integration merkt sich Preise aus dem Zustandsverlauf, den der Recorder normalerweise nur 10 Tage aufhebt. Für Stunden vor diesem Update gilt das nur, soweit der Verlauf noch vorhanden war. Ältere Stunden bekommen den Festpreis.
- Die Einspeisevergütung darf 0 ct sein.

### Sonstiges

- Beim Entfernen der Integration werden ihre Speicherdateien und Hinweise gelöscht.
- Die Einrichtung wartet nicht mehr auf die Berechnung der Historie. Die läuft im Hintergrund.

### Bekannte Einschränkungen

- Rückwirkende Preise lassen sich nicht eintragen. Ein neuer Wert gilt ab dem Zeitpunkt, an dem du ihn setzt.
- Ein versehentlich falsch gesetzter Preis bleibt für die betroffenen Stunden gespeichert.
- Fügst du im Energie-Dashboard einen Zähler hinzu, gilt er nur für neue Stunden. Für die Vergangenheit drückst du „Neu berechnen“.
- Die Prognose „Amortisiert am“ ist im ersten Betriebsjahr nur ein grober Wert, weil sie von der Jahreszeit abhängt.
