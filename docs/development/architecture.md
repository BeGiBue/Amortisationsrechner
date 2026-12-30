# Architektur und Ressourcen

Ergänzt die [Projektregeln](../../AGENTS.md).

- Nutze bevorzugt vorhandene Funktionen von Home Assistant (Energie-Dashboard, Recorder-Statistik, Config Flow) und dessen Entwicklungsrichtlinien. Halte eigenen Code und Abhängigkeiten gering. Neue Abhängigkeiten vorab abstimmen.
- Blockiere weder die Einrichtung noch den Start von Home Assistant mit langen Berechnungen. Datenbankabfragen laufen im Recorder-Thread, in Blöcken und nur für neue Stunden und die letzten 3 Tage.
- Grundlage der Rechnung sind die selbst gespeicherten Energiewerte je Stunde oder Viertelstunde. `database.py` legt sie in einer SQLite-Datei ab, `ledger.py` entscheidet, welche Tage ersetzt werden. Preise werden getrennt davon angewendet. Kein Ablauf darf gespeicherte Werte ersatzlos verwerfen, auch „Neu berechnen“ nicht.
- Halte den Arbeitsspeicher klein: Lade Energiewerte und Preise nur blockweise aus der Datenbank. Dauerhaft im Speicher liegen nur Tageswerte.
- Datenbankzugriffe laufen im Executor. Zusammengehörige Änderungen stehen in einem Schreibvorgang.
- Die Statistik `pv_amortisation:savings` (`savings_statistics.py`) muss je Tag dieselbe Summe haben wie die Tageswerte. Weicht ihr letzter Stand ab, wird sie neu geschrieben.
- Interne Schnittstellen von Home Assistant (z. B. die Konfiguration des Energie-Dashboards) defensiv lesen und bei jeder neuen HA-Version prüfen.
- Erkläre Fehler mit Ursache und Handlungsmöglichkeit, im Log und wo möglich in der Oberfläche.
- Erhalte Einstellungen bei Formatänderungen vollständig (Migration). Lege dem Inhaber die Umstellung, Risiken und den Weg zurück vorab vor.
