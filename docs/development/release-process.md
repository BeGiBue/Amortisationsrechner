# Freigabe und Veröffentlichung

Ergänzt die [Projektregeln](../../AGENTS.md).

1. Aufgabe als Issue erfassen. Umsetzung erst nach ausdrücklicher Freigabe des Inhabers.
2. Eigenen Arbeitszweig von `main` anlegen. Überschneidungen mit offenen Pull Requests vor Änderungen klären.
3. Umsetzen, README und Übersetzungen synchron halten, Beschlüsse in DECISIONS.md dokumentieren, Prüfungen nach [Prüfplan](testing.md) durchführen.
4. Pull Request mit [Abschlussbericht](../../.github/pull_request_template.md) anlegen und dem Inhaber in Klartext erklären. Zwei unabhängige Reviews zum selben Stand einholen.
5. Zusammenführen nach `main` nur durch den Inhaber oder mit seiner ausdrücklichen Zustimmung.
6. **Versionen und Releases:** Versionsnummer in `manifest.json`, Eintrag in CHANGELOG.md und GitHub-Release nur nach ausdrücklicher Zustimmung. Der Agent schlägt Version und Changelog vor. HACS bietet nur veröffentlichte Releases an; der Stand von `main` allein ist keine Veröffentlichung.
7. Eine automatische Release-Erstellung wird nur mit Zustimmung des Inhabers eingerichtet.
