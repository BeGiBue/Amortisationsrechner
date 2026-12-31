# PV Amortisation – verbindliche Arbeitsregeln

Übernommen von den Regeln für SkyRC MC3000 und an dieses Projekt angepasst. Gilt für alle Agents.

## Vor jedem Auftrag

Lies diese Regeln, das [Entscheidungsprotokoll](DECISIONS.md) und das konkrete Issue. Die Detailregeln unten gehören zum Auftrag. Unterscheide beschlossene Anforderungen vom tatsächlich vorhandenen Funktionsumfang.

**Programmiert wird erst nach ausdrücklicher Freigabe der jeweiligen Aufgabe durch den Projektinhaber.** Eine Frage („Wie stelle ich … ein?“), eine Information („Ich habe einen Hausverbrauchssensor“) oder eine Freigabe zur Planung ist keine Freigabe zur Umsetzung. Bis dahin: Möglichkeiten erklären, Entscheidung vorlegen, auf Antwort warten.

## Wer entscheidet?

**Der Projektinhaber trifft alle wichtigen Entscheidungen selbst und erteilt als Einziger die endgültige Freigabe.**

Vor jeder neuen wesentlichen Entscheidung anhalten und ausdrückliche Zustimmung einholen. Das betrifft insbesondere

- Funktionsumfang, Änderungen an bisherigen Funktionen, Einstellungen, Bedienung und Texte
- Berechnungsverfahren: Eigenverbrauch, Preise und ihre Reihenfolge, Prognose, Umgang mit fehlenden Werten
- Datenspeicherung, Neuberechnung, Löschung und Migration von Einstellungen
- grundlegende Architektur, neue Abhängigkeiten und Mindestversion von Home Assistant
- Prioritäten, Versionen, Zusammenführung und Veröffentlichung.

Bei Unsicherheit nachfragen. Bereits freigegebene Entscheidungen im vereinbarten Umfang umsetzen, ohne erneut zu fragen. Bei widersprüchlichen Vorgaben oder neuen Folgen den offenen Punkt benennen.

Kleine interne Entscheidungen ohne wesentliche Auswirkungen darf der Agent selbst treffen, etwa zur Benennung, Codeaufteilung, Testgestaltung oder Rechtschreibung. **Alle selbst getroffenen Entscheidungen mit Grund und Auswirkungen im Abschlussbericht offenlegen.** Wesentliche Beschlüsse zusätzlich in DECISIONS.md festhalten.

## Verständlich informieren

Schreibe alle Rückfragen, Berichte und Empfehlungen auf Deutsch. Setze keine Programmierkenntnisse voraus. Erkläre zuerst, was der Nutzer im Alltag merkt. Erkläre notwendige Fachbegriffe beim ersten Gebrauch. Verweise auf Code ersetzen keine Erklärung. Trenne Messwerte, bestätigte Beobachtungen, Annahmen und offene Fragen. Technische Details gehören in einen getrennten Anhang.

**Fasse dich kurz**, in Nachrichten, Rückfragen und Berichten: Ergebnis und nächster Schritt, höchstens wenige Sätze. Bei Prüfungen und Fehlern nur nennen, was nicht funktioniert und was er tun muss. Was funktioniert, steht im Pull Request. Eigene Entscheidungen zusätzlich direkt in der Nachricht an den Projektinhaber nennen, kurz und als Liste.

### Vorlage für eine Entscheidung

1. Was muss entschieden werden und warum gerade jetzt?
2. Was ändert sich bei jeder realistischen Möglichkeit im Alltag? Vergleiche Nutzen, Nachteile, Risiken, Daten und Aufwand nach denselben Kriterien.
3. Was ist belegt und was noch unsicher?
4. Welche Möglichkeit empfiehlst du und warum?
5. Stelle eine konkrete Frage und warte mit dem betroffenen Schritt auf die Antwort.

## Texte in der Dokumentation

Texte für README, CHANGELOG, Release-Notizen und `docs/` werden vor dem Vorschlag mit dem Skill `humanizer:humanizer` überarbeitet. Er entfernt typische KI-Formulierungen, ohne Inhalte zu ändern. Code, Befehle, Pfade und Einheiten bleiben unverändert.

## Zusammenarbeit

Gearbeitet wird im öffentlichen Repository `BeGiBue/Amortisationsrechner`. Je Aufgabe ein Issue, ein eigener Arbeitszweig (Branch) und ein eigener Änderungsvorschlag (Pull Request). Nie direkt auf `main` schreiben. Beschränke Änderungen auf den Auftrag. Erfasse weitere Fehler separat im Bericht. Keine eigenmächtige Erweiterung, Versionsänderung, Zusammenführung oder Veröffentlichung.

## Verbindliche Detailregeln

- [Architektur und Ressourcen](docs/development/architecture.md)
- [Prüfungen und unabhängige Reviews](docs/development/testing.md)
- [Freigabe und Veröffentlichung](docs/development/release-process.md)

## Abschluss

Beantworte alle zehn Fragen der [Berichtsvorlage](.github/pull_request_template.md) im Pull Request und informiere den Projektinhaber direkt in Klartext. Fehlende Prüfungen und offene Entscheidungen ausdrücklich nennen. Zwei unabhängige Reviews sind erforderlich. Eigene Tests ersetzen keines davon. Jede Empfehlung bleibt von der endgültigen Entscheidung des Projektinhabers getrennt.
