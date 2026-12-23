# Architektur und Ressourcen

Ergänzt die [Projektregeln](../../AGENTS.md).

- Nutze bevorzugt vorhandene Funktionen von Home Assistant (Energie-Dashboard, Recorder-Statistik, Config Flow) und dessen Entwicklungsrichtlinien. Halte eigenen Code und Abhängigkeiten gering. Neue Abhängigkeiten vorab abstimmen.
- Blockiere weder die Einrichtung noch den Start von Home Assistant mit langen Berechnungen. Datenbankabfragen laufen im Recorder-Thread, in Blöcken und nur für neue Stunden und die letzten 3 Tage.
- Grundlage der Rechnung sind die selbst gespeicherten Stundenwerte (`ledger.py`). Preise werden getrennt davon angewendet. Automatische Abläufe dürfen gespeicherte Stunden nie ersatzlos verwerfen, das darf nur „Neu berechnen“.
- Interne Schnittstellen von Home Assistant (z. B. die Konfiguration des Energie-Dashboards) defensiv lesen und bei jeder neuen HA-Version prüfen.
- Erkläre Fehler mit Ursache und Handlungsmöglichkeit, im Log und wo möglich in der Oberfläche.
- Erhalte Einstellungen bei Formatänderungen vollständig (Migration). Lege dem Inhaber die Umstellung, Risiken und den Weg zurück vorab vor.
