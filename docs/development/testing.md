# Prüfungen und unabhängige Reviews

Ergänzt die [Projektregeln](../../AGENTS.md).

Prüfe bei Bearbeitung die Akzeptanzkriterien und die betroffenen bisherigen Funktionen: Rechenergebnisse, Einrichtung und Optionen, Fehlerfälle, Neuberechnung, Migration bestehender Einstellungen und Kompatibilität mit der Mindestversion von Home Assistant.

| Ebene | Prüfumfang |
|---|---|
| Rechenlogik | Automatische Tests mit Beispielstunden und bekannten Ergebnissen |
| Simuliertes Home Assistant | Recorder, Energie-Dashboard (altes und neues Format), Statistiken in Wh und kWh, Einrichtungsdialog |
| Echte Anlage des Inhabers | Werte mit Energie-Dashboard bzw. Wechselrichter-App vergleichen, nur durch den Inhaber oder mit seiner Zustimmung |

Simulation und echte Anlage getrennt ausweisen. Fehlende Prüfungen mit Grund und verbleibendem Risiko nennen.

## Zwei getrennte Beurteilungen

Zwei verschiedene, an der Umsetzung unbeteiligte Prüfer beurteilen denselben Stand unabhängig voneinander. Prüfer setzen nicht selbst um. Jeder erstellt einen eigenen verständlichen Bericht.

1. Technisch – Rechenrichtigkeit, Zuverlässigkeit, Datenintegrität, Wartbarkeit und Ressourcenverbrauch.
2. Funktional – Vereinbarte Anforderungen, Alltagstauglichkeit, Verständlichkeit der Einstellungen und Texte anhand konkreter Abläufe.

Je Bericht geprüften Stand, Umfang, Befunde, praktische Folgen, offene Punkte und eine begründete Empfehlung nennen.

- 🟢 Freigabe empfohlen
- 🟡 Freigabe mit bekannten Einschränkungen möglich
- 🔴 Nacharbeit erforderlich

Fehlende Reviews als offen kennzeichnen. Die endgültige Freigabe liegt ausschließlich beim Projektinhaber.
