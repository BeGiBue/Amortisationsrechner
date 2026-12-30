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

Du brauchst Home Assistant ab Version 2024.12. Im Energie-Dashboard ist mindestens eine PV-Anlage eingetragen. Die Integration nutzt dort alle PV-Anlagen, Netzbezug und Einspeisung, Batterien und, wenn vorhanden, den Hausverbrauch. Steht ein Balkonkraftwerk im Dashboard, zählt sein Strom zur Ersparnis. Dann gehören auch seine Kosten in die Anschaffungskosten.

## Einstellungen

| Feld | Bedeutung |
|---|---|
| Anschaffungskosten | Gesamtkosten inkl. Batterie. Bei Erweiterungen den Betrag erhöhen. |
| Inbetriebnahme | Statistik vor diesem Tag wird ignoriert (optional). |
| Ersparnis vor Statistikbeginn | Ersparnis aus der Zeit, bevor HA Daten hatte, z. B. aus der Wechselrichter-App (optional). |
| Strompreis / Einspeisevergütung (Festpreis) | In ct/kWh. Strompreis mindestens 0,01, Vergütung ab 0. Gilt für Stunden, für die keine Preis-Entität gewählt war oder sie noch keinen Wert hatte. Ein neuer Betrag gilt ab der Stunde, in der du ihn speicherst. |
| Strompreis-Entität / Vergütungs-Entität | Eigene Preise als `sensor`, `input_number` oder `number`, z. B. Tibber (optional). Einheit €/kWh, ct/kWh oder €/MWh; ohne Einheit gelten Werte ab 1 als ct/kWh. Ein neuer Wert gilt ab der Viertelstunde seiner Änderung, eine andere Entität ab ihrer Auswahl oder ab dem Datum, das du zugleich im Feld darunter einträgst. |
| Strompreis-Entität gilt ab / Vergütungs-Entität gilt ab | Ab diesem Tag gilt die gewählte Preis-Entität. Davor gilt eine früher gewählte Entität, sonst der Festpreis. Leer = ab Installation der Integration, bei einer später gewählten Entität ab ihrer Auswahl. |
| Einspeisevergütung ab | Vor diesem Tag wird Einspeisung mit 0 bewertet, z. B. bis zur Anmeldung beim Netzbetreiber. Leer = immer Vergütung. |

Alle Werte sind später unter *Konfigurieren* → *Einstellungen ändern* änderbar. Neue Preise gelten ab der Änderung, ältere Stunden behalten ihren Preis, auch nach „Neu berechnen“.

### Tarif wechseln

- Mit Festpreis oder `input_number`: Trage den neuen Preis am Tag des Wechsels ein und lass das Datum der Entität stehen. Hast du ihn verpasst, ändere den Preis jetzt und trage ihn zusätzlich für die Tage seit dem Wechsel als Zeitraum ein (nächster Abschnitt).
- Mit einer neuen Preis-Entität: Wähle sie aus und trage bei „Strompreis-Entität gilt ab“ den ersten Tag des neuen Tarifs ein. Davor gelten die Preise der alten Entität.
- Falsche Entität gewählt: Wähle die richtige und speichere. Damit sie auch für die Zeit davor gilt, ändere danach „Strompreis-Entität gilt ab“ um einen Tag, speichere und stelle das richtige Datum wieder ein. Stand dort noch kein Datum, reicht es, das richtige einzutragen.

Für die Vergütung gilt dasselbe mit „Vergütungs-Entität gilt ab“.

### Falschen Preis berichtigen

Unter *Konfigurieren* → *Preis für einen Zeitraum eintragen* legst du für Strompreis oder Vergütung einen festen Preis von einem Tag bis zu einem anderen fest. Er hat Vorrang vor Festpreis, Preis-Entität und „Einspeisevergütung ab“. Überschneiden sich Zeiträume, gilt der zuletzt eingetragene. So kannst du auch einen Tarif aus der Zeit vor der Installation nachtragen. Der Preis gilt immer für ganze Tage. Eingetragene Preise lassen sich im selben Menü löschen.

Hast du dich nach dem Einrichten beim Festpreis vertippt, trage den richtigen auch für die Vergangenheit ein. Eine Änderung in den Einstellungen gilt nur ab jetzt.

### Dynamischer Tarif und Direktvermarktung

Liefert deine Preis-Entität schon den Endpreis (z. B. Tibber), brauchst du diesen Abschnitt nicht. Liefert sie den reinen Börsenpreis, ergänzt du den Rest unter *Konfigurieren* → *Börsenpreis: Aufschläge, Marktprämie, Gebühren*:

| Eintrag | Wirkung |
|---|---|
| Bezug: Aufschlag | In ct/kWh inkl. Mehrwertsteuer, z. B. Netzentgelt, Umlagen, Stromsteuer. Auf Wunsch nur zu bestimmten Uhrzeiten oder in bestimmten Monaten, etwa für zeitvariable Netzentgelte. Mehrere passende Aufschläge werden addiert. |
| Bezug: Mehrwertsteuer | In Prozent auf den Preis der Entität. |
| Einspeisung: Marktprämie eines Monats | In ct/kWh aus deiner Abrechnung. Bis du sie einträgst, fehlt sie in der Ersparnis. |
| Einspeisung: Abzug je kWh | Was der Direktvermarkter je kWh einbehält. |
| Einspeisung: monatliche Gebühr | In €. Mindert die Ersparnis jeden Tag anteilig, auch ohne Einspeisung. |

```
Strompreis = Preis der Entität × (1 + Mehrwertsteuer) + Aufschläge
Vergütung  = Preis der Entität + Marktprämie − Abzug
```

Die Einträge gelten nur für Stunden, in denen eine Preis-Entität den Börsenpreis liefert. Ausnahme ist die monatliche Gebühr, sie zählt immer. Festpreise und für einen Zeitraum eingetragene Preise sind Endpreise und bleiben unverändert. Den Grundpreis deines Stromtarifs trägst du nicht ein, weil du ihn auch ohne PV-Anlage zahlst.

Beispiel: Der Börsenpreis ist 10 ct, die Mehrwertsteuer 19 %, die Aufschläge zusammen 15 ct. Selbst genutzter Strom spart dann 10 × 1,19 + 15 = 26,9 ct/kWh.

Ob alles stimmt, siehst du an „Zuletzt genutzter Strompreis“ und „Zuletzt genutzte Einspeisevergütung“. Dort steht der fertige Preis der letzten gerechneten Viertelstunde.

Jeder Eintrag gilt ab dem Tag, den du angibst, auch rückwirkend. Mehrwertsteuer, Abzug und Gebühr gelten bis zum nächsten Eintrag derselben Art. Ändert sich ein Aufschlag, beende den alten über *Bezug: Aufschlag beenden* und lege den neuen ab dem nächsten Tag an. So behalten alte Stunden ihren Preis. Löschen wirkt dagegen auch auf die Vergangenheit.

#### In die Direktvermarktung einsteigen

1. Unter *Einstellungen ändern* den Sensor mit dem Börsenpreis als Vergütungs-Entität wählen und zugleich bei „Vergütungs-Entität gilt ab“ den ersten Tag der Direktvermarktung eintragen. Davor gilt weiter deine bisherige Vergütung.
2. Abzug und monatliche Gebühr ab diesem Tag eintragen.
3. Nach jeder Abrechnung die Marktprämie des Monats eintragen. Am genauesten: Teile den Betrag der Marktprämie in € durch alle eingespeisten kWh des Monats und nimm das Ergebnis mal 100. Dann stimmt die Summe auch, wenn die Prämie für Stunden mit negativen Preisen entfällt.

#### Entität wechseln oder aussteigen

Wählst du eine andere Preis-Entität und hast schon Einträge, fragt die Integration, ob die neue den Börsenpreis oder schon den Endpreis liefert. Beim Endpreis rechnet sie nichts dazu. Hattest du vor dem Börsentarif eine Entität mit Endpreis, trage Steuer und Aufschläge erst ab dem ersten Tag des Börsentarifs ein. Gib beim Wechsel auch diesen Tag als Beginn der Entität an. Für die Zeit mit der alten Entität bleibt alles, wie es war. Die Antwort kannst du im selben Menü unter *Börsenpreis oder Endpreis?* ändern, auch für früher gewählte Entitäten. Das gilt dann auch für vergangene Stunden mit dieser Entität.

Endet die Direktvermarktung, leere die Vergütungs-Entität oder wähle eine andere. Gilt noch eine monatliche Gebühr, fragt die Integration nach dem ersten Tag ohne Gebühr. Leerst du das Feld erst einige Tage nach dem Ende, trage die neue Vergütung für diese Tage als Zeitraum ein.

Negative Börsenpreise rechnet die Integration mit: Einspeisung mindert dann die Ersparnis. Regelt dein Vermarkter die Anlage in dieser Zeit ab, wird nichts eingespeist und nichts abgezogen.

#### Viertelstundenpreise

Mit einer Preis-Entität rechnet die Integration je Viertelstunde. Die Energiemengen dafür kommen aus den 5-Minuten-Werten von Home Assistant, die es nur für etwa 10 Tage gibt. Für ältere Stunden gilt das Stundenmittel. Das gilt auch, wenn einem Zähler die 5-Minuten-Werte fehlen oder sie nicht zur Stunde passen, zum Beispiel bei importierter Statistik.

## Rechnung

Pro Stunde, mit einer Preis-Entität pro Viertelstunde:

```
Eigenverbrauch = Hausverbrauch − Netzbezug                                  (Hausverbrauch im Dashboard eingetragen)
Eigenverbrauch = PV − Einspeisung − Batterieladung + Batterieentladung    (sonst, „PV-Formel“)
Ersparnis      = Eigenverbrauch × Strompreis + Einspeisung × Vergütung
```

Mit Hausverbrauch zählen nur Werte von der Wechselstromseite. Das ist genauer, wenn der Wechselrichter die PV-Erzeugung auf der Modulseite (DC) misst, wie viele Hybridwechselrichter. Den Eintrag „Hausverbrauch“ gibt es im Energie-Dashboard ab Home Assistant 2026.11. Der Zähler soll den gesamten Verbrauch im Haus in kWh zählen, ohne das Laden der Batterie. Fehlt der Eintrag, rechnet die Integration ohne Hinweis mit der PV-Formel. Ob der Hausverbrauch genutzt wird, zeigt das Attribut `preisquellen_stunden`: `self_house` muss größer als 0 sein. Für Stunden vor seiner ersten Statistik rechnet die Integration mit der PV-Formel und meldet das unter Einstellungen → Reparaturen.

Fehlt in der Statistik eine Stunde, schreibt Home Assistant deren Energie der nächsten vorhandenen Stunde zu. Die Integration rechnet deshalb ohne Sonderregel weiter. Eine einzelne Stunde kann dann negativ sein, die Tagessumme stimmt.

### Welcher Preis gilt

1. Ein Preis, den du für den Zeitraum eingetragen hast.
2. Der Preis der Entität, die zu dieser Zeit galt: ihr Mittel aus der Statistik, sonst ihr Zustandsverlauf, sonst der gemerkte Preis.
3. Galt keine Entität oder kennt die Integration keinen Wert von ihr, der Festpreis, der zu dieser Stunde eingestellt war.

Kosten aus dem Energie-Dashboard nutzt die Integration nicht.

Zum Preis der Entität kommen die Einträge aus „Dynamischer Tarif und Direktvermarktung“.

Bei einem Sensor mit Langzeitstatistik (z. B. Tibber) zählt das Mittel der Viertelstunde. Bei einer Entität ohne Statistik (z. B. `input_number`) gilt der letzte Wert der Viertelstunde: Änderst du sie um 14:37 Uhr, rechnet die Integration ab 14:30 Uhr mit dem neuen Preis.

Home Assistant hebt den Zustandsverlauf normalerweise nur 10 Tage auf. Deshalb merkt sich die Integration alle Preise der Entitäten, ohne Aufschläge.

Liefert eine Entität mehr als 200 ct/kWh, rechnet die Integration damit und zeigt unter Einstellungen → Reparaturen einen Hinweis.

### Prognose

Restbetrag ÷ durchschnittliche Ersparnis pro Tag der letzten 365 Tage (bei jüngeren Anlagen: der bisherigen Laufzeit). Im ersten Jahr hängt das Datum stark von der Jahreszeit ab. Solange weniger als 365 Tage Daten vorliegen, steht das Attribut `vorlaeufig` auf `true`.

Nicht berücksichtigt: Wartung, Versicherung, Degradation, Finanzierung.

## Entitäten

| Entität | Inhalt |
|---|---|
| Ersparnis gesamt | € seit Inbetriebnahme inkl. Startwert, mit Attributen (siehe unten) |
| Amortisation | % der Anschaffungskosten |
| Restbetrag | € bis zur Amortisation |
| Voraussichtlich amortisiert am | Prognose, nach der Amortisation das tatsächliche Datum |
| Ersparnis heute / diesen Monat / dieses Jahr | € |
| Zuletzt genutzter Strompreis / zuletzt genutzte Einspeisevergütung | In ct/kWh, mit Steuer, Aufschlägen und Abzügen. Gilt für die letzte gerechnete Stunde, mit Preis-Entität für die letzte Viertelstunde (Attribut `stunde`), steht unter „Diagnose“ |
| Neu berechnen (Button) | Liest die Zählerwerte neu aus der Statistik, die Preise bleiben (siehe „Funktionsweise“) |

### Ersparnis für einen gewählten Zeitraum

Die Integration schreibt die Ersparnis je Stunde als Statistik `pv_amortisation:savings` in Home Assistant, auch für die Zeit vor der Installation. „Ersparnis vor Statistikbeginn“ ist nicht enthalten. Änderst du Preise für die Vergangenheit, wird die Statistik berichtigt. Damit folgt eine Karte der Datumsauswahl des Energie-Dashboards:

```yaml
type: vertical-stack
cards:
  - type: energy-date-selection
  - type: statistic
    name: Ersparnis
    entity: pv_amortisation:savings
    stat_type: change
    period: energy_date_selection
```

### Attribute

Attribute von „Ersparnis gesamt“:

| Attribut | Inhalt |
|---|---|
| `berechnet_bis`, `eigene_preise_ab` | Zeitpunkte in Ortszeit, bei zwei Preis-Entitäten der frühere Beginn |
| `preisquellen_stunden` | Zahl der Stunden je Preis und Formel, siehe nächste Tabelle |
| `gemerkte_preise_stunden` | Stunden mit gemerktem Preis je Preisart |
| `berechnung_laeuft` | `true`, solange die Historie noch gerechnet wird |

Das Attribut `quelle` der beiden Preis-Sensoren nennt die Herkunft: `fixed`, `sensor`, `corrected` oder `before_feed_in`, Bedeutung wie in der nächsten Tabelle.

| Schlüssel in `preisquellen_stunden` | Bedeutung |
|---|---|
| `import_fixed`, `export_fixed` | Festpreis |
| `import_sensor`, `export_sensor` | Preis-Entität |
| `import_corrected`, `export_corrected` | für den Zeitraum eingetragener Preis |
| `export_before_feed_in` | Stunden vor „Einspeisevergütung ab“, mit 0 bewertet |
| `self_house`, `self_pv` | Eigenverbrauch aus Hausverbrauch oder mit der PV-Formel |

## Funktionsweise

Beim ersten Start liest die Integration die gesamte Statistik im Hintergrund. Bis alles fertig ist, sind die Sensoren „nicht verfügbar“. Danach sucht sie alle 30 Minuten nach neuen Stunden.

Eigenverbrauch und Einspeisung speichert sie für jede Stunde selbst. Alte Stunden bleiben so erhalten, auch wenn du einen Zähler tauschst, einen Sensor umbenennst oder Home Assistant eine neue Datenbank anlegt. Nur Stunden, in denen beim Tausch kein Zähler lief, können etwas zu hoch oder zu niedrig sein. Änderst du Preise, bleiben die gespeicherten Energiemengen gleich.

Die letzten 3 Tage liest sie bei jeder neuen Stunde noch einmal, damit verspätete Werte mitzählen. Kommen Werte noch später, drücke „Neu berechnen“.

### Wann du „Neu berechnen“ brauchst

- Du hast dem Energie-Dashboard einen Zähler mit älteren Werten hinzugefügt, zum Beispiel den Hausverbrauch oder ein Balkonkraftwerk, und er soll auch für die Vergangenheit zählen.
- Du hast im Energie-Dashboard einen falschen Zähler durch den richtigen ersetzt.
- Werte sind mehr als 3 Tage verspätet angekommen oder du hast die Statistik in Home Assistant berichtigt.

Ein gespeicherter Tag wird dabei nur ersetzt, wenn die Statistik jedes Zählers aus dem Energie-Dashboard vor ihm beginnt und bis zu seinem Ende reicht. Sonst bleibt der Tag, wie er war, etwa nach einem Zählertausch oder mit einer neuen Datenbank. Kurze Lücken stören nicht, zum Beispiel wenn ein Sensor nachts nicht verfügbar ist. Fehlen einem Zähler 24 Stunden oder mehr, bleiben die betroffenen Tage, wie sie waren. Hast du einen Zähler für weniger als 24 Stunden durch einen anderen ersetzt, fehlen dessen Werte nach „Neu berechnen“.

Steht nach einem Tausch der alte Zähler noch neben dem neuen im Dashboard, reicht keiner von beiden über alle Tage. „Neu berechnen“ erneuert dann nur die letzten 3 Tage.

Es zählen die Zähler, die jetzt im Dashboard stehen. Hast du dort eine PV-Anlage oder Batterie ersatzlos entfernt, fehlt ihr Anteil nach „Neu berechnen“ auch in der Vergangenheit.

Willst du ganz neu beginnen, entferne die Integration und richte sie neu ein. Dabei gehen alle Einstellungen, die gemerkten Preise und alle Werte verloren, für die Home Assistant keine Statistik mehr hat.

„Ersparnis heute“ hinkt bis zu etwa 1,5 Stunden hinterher, weil Home Assistant die Statistik erst nach jeder vollen Stunde schreibt.

### Dateien

Im Ordner `.storage` legt die Integration zwei Dateien an. Beim Entfernen der Integration werden sie und die Statistik `pv_amortisation:savings` gelöscht.

| Datei | Inhalt | Größe pro Jahr |
|---|---|---|
| `pv_amortisation.<id>` | Tageswerte | unter 0,1 MB |
| `pv_amortisation.<id>.db` | Eigenverbrauch, Einspeisung und gemerkte Preise | etwa 0,3 MB mit Festpreisen, bis 5 MB mit zwei Preis-Entitäten |

Im Arbeitsspeicher liegen nur die Tageswerte. Alles andere lädt die Integration abschnittsweise, wenn sie es braucht.

Nach dem Update von einer Version vor 0.8.0 liegen dort außerdem `pv_amortisation.<id>.energy` und `pv_amortisation.<id>.prices`. Sie dienen nur noch dem Rückweg auf die alte Version.

Die Integration liest die Konfiguration des Energie-Dashboards über interne Home-Assistant-Funktionen. Ein HA-Update kann das ändern.

## Wenn etwas nicht stimmt

Schau zuerst unter Einstellungen → Reparaturen. Dort meldet die Integration, wenn

- ein Zähler seit 24 Stunden keine Werte liefert,
- Einspeisung oder Netzbezug mehr als einen Tag später Statistik haben als die PV-Anlage (Netzbezug nur, wenn der Hausverbrauch im Dashboard steht),
- der Hausverbrauch später oder noch keine Statistik hat,
- eine Preis-Entität mehr als 200 ct/kWh liefert.

Zähler, deren Statistik ein Anbieter importiert (Kennung mit Doppelpunkt, z. B. `tibber:…`), prüft die Integration nicht auf fehlende Werte. Sie kommen oft Tage später.

Findest du den Fehler nicht, öffne ein [Issue](https://github.com/BeGiBue/Amortisationsrechner/issues) mit Debug-Log: Einstellungen → Geräte & Dienste → PV Amortisation → Drei-Punkte-Menü → *Debug-Protokollierung aktivieren*, eine Stunde warten und die Protokollierung wieder deaktivieren. Home Assistant lädt die Datei dann herunter. Sie kann Namen deiner Geräte enthalten.

## Entwicklung

```
python -m pytest tests
```

## Lizenz

[AGPL-3.0-only](LICENSE)
