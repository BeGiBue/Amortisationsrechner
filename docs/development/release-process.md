# Freigabe und Veröffentlichung

Ergänzt die [Projektregeln](../../AGENTS.md).

1. Aufgabe als Issue erfassen. Umsetzung erst nach ausdrücklicher Freigabe des Inhabers.
2. Eigenen Arbeitszweig von `main` anlegen. Überschneidungen mit offenen Pull Requests vor Änderungen klären.
3. Umsetzen, README und Übersetzungen synchron halten, Beschlüsse in DECISIONS.md dokumentieren, Prüfungen nach [Prüfplan](testing.md) durchführen.
4. Pull Request mit [Abschlussbericht](../../.github/pull_request_template.md) anlegen und dem Inhaber in Klartext erklären. Zwei unabhängige Reviews zum selben Stand einholen.
5. Zusammenführen nach `main` nur durch den Inhaber oder mit seiner ausdrücklichen Zustimmung.
6. **Versionen und Releases:** Versionsnummer in `manifest.json`, Eintrag in CHANGELOG.md und GitHub-Release nur nach ausdrücklicher Zustimmung. Der Agent schlägt Version und Changelog vor. HACS installiert nur Releases, weil es die ZIP-Datei daraus lädt. Der Stand von `main` lässt sich dort nicht installieren.
7. **Automatisches Release:** Sobald auf `main` in `manifest.json` eine Version steht, zu der es noch kein Release gibt, startet `release.yml` alle Prüfungen. Sind sie bestanden, legt GitHub Tag `v<Version>` und Release mit `pv_amortisation.zip` an. Der Text kommt aus dem Abschnitt der Version in CHANGELOG.md. **Steht auf `main` eine Version ohne Release, veröffentlicht jedes Zusammenführen sie, auch wenn der Pull Request die Nummer nicht ändert.** Versionen mit `b1` oder `rc1` am Ende werden Vorabversionen.
8. Scheitert ein Release, lässt es sich unter Actions → Release → „Run workflow“ mit der Versionsnummer wiederholen. „Release-Notes“ überträgt nachträglich geänderte Texte aus CHANGELOG.md in die vorhandenen Releases.
