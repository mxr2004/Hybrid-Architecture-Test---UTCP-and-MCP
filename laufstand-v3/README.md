# Laufstand vom 13. Dezember 2026

Beide Dateien in diesem Ordner wurden am 16. Dezember aus dem Auswertungsstand rekonstruiert. Ihre SHA-256-Werte entsprechen den ursprünglichen Feldern `sources_sha256["bench_agent_v3.py"]` und `preregistration_sha256` in allen acht Laufmetadaten. Das belegt die Übereinstimmung mit den dokumentierten Werten. Eine unabhängige Datierung ist damit nicht verbunden.

Beim Skript wurden die nachträgliche Normalisierung und die optionale Übergabe gespeicherter Zustandsänderungen zurückgenommen und die Prüfversion auf 1 gesetzt. Der Versuchsplan endet vor dem Nachtrag 2.1. Die Dateien dienen dem Versionsvergleich. Für die erneute Auswertung der gespeicherten Spuren gelten die Dateien im übergeordneten Projektordner.

## Prüfung

Die nachträglich erstellte Datei `SHA256SUMS` je Lauf enthält zuerst beide Laufstände, danach beide Auswertungsstände und schließlich die drei veröffentlichten Laufdateien. In `meta.json` wurde der Gateway-Hostname anonymisiert und die zugehörige Prüfsumme aktualisiert. `tasks.json` und `trials.jsonl` sind unverändert. Im Verzeichnis `praxis-projekt` ausführen

```sh
for manifest in eval-results-v3/20261213T213405Z_*/SHA256SUMS; do
    shasum -a 256 -c "$manifest" || exit 1
done
```

Der Aufgabenhash in den Metadaten bezieht sich auf das mit Python über `json.dumps(tasks, sort_keys=True)` serialisierte Objekt. Der Eintrag für `tasks.json` in `SHA256SUMS` prüft die Dateibytes einschließlich Formatierung.
