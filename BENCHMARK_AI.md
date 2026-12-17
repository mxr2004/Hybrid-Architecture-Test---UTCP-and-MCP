# KI-Erklärung des Live-Benchmarks

Die Erklärung ist ein separater, ausdrücklich vom Benutzer ausgelöster Online-Aufruf; der Benchmark selbst ruft kein LLM auf. Vor dem Aufruf muss die Oberfläche über die Übermittlung an den konfigurierten AI Hub und mögliche Kosten informieren. Der Modelltext ist eine unsichere Interpretation, keine garantierte fachliche Richtigkeit.

## Vertrag

Alle POSTs verwenden wie die anderen Live-Endpunkte JSON, den lokalen Host, den passenden `Origin` und `X-Demo-Token`.

* `POST /api/live/benchmark` mit `{"repetitions": 2}` (1–20) antwortet bei Erfolg mit `{"report": {...}, "report_id": "..."}`. Die ID ist zufällig und prozesslokal.
* `POST /api/live/benchmark/explain` mit `{"report_id": "..."}` antwortet bei Erfolg mit `{"explanation": "..."}`. Es werden keine vom Client gelieferten Berichtsdaten akzeptiert. Eine neue explizite Anfrage kann erneut Kosten verursachen; es gibt keine automatische Wiederholung.
* Fehlende oder zusätzliche Felder: `400 invalid_request`. Bericht nicht vorhanden, ausgetauscht oder ungültig: `409 benchmark_not_available`. Beschäftigt: `409 busy`; beschädigter Environment-Store: `503 environment_restore_failed`. Ungültiger Bericht bzw. unsichere Anfrage: `400 invalid_report` bzw. `400 unsafe_request`; Providerfehler: `502 provider_failed`; Timeout: `504 provider_timeout`. Keine Provider-Rohfehler werden zurückgegeben.

Nur der zuletzt erfolgreich abgeschlossene Bericht wird im Speicher gehalten; ein neuer Benchmark invalidiert den vorherigen bereits beim Start, auch wenn er später fehlschlägt. Setup- und Environment-Änderungen sowie ein Neustart invalidieren ihn ebenfalls. Eine ID verhindert, dass ein Tab versehentlich den neueren Bericht eines anderen Tabs erklären lässt. Bei gleichzeitigem Live-Vorgang folgt `busy`, keine Warteschlange.

## Datenminimierung

Übermittelt werden ausschließlich feste Methodik und für MCP, UTCP und Hybrid Wiederholungs- und Erfolgszahlen, Sollpfadanzahl sowie Anzahl, Median und p95 erfolgreicher Aufrufmessungen. Die freie Methodik und die sonstigen Felder des Berichts werden nicht übernommen: insbesondere keine Repositorynamen, Host-/Systemdaten, Einzelversuche, Fehlermeldungen oder Zugangsdaten. Der AI-Hub-Key steht ausschließlich im Authorization-Header. Bekannte Secrets und der konfigurierte Repositoryname werden zusätzlich gegen URL und Nutzlast geprüft; Modellantworten mit bekannten Secrets werden verworfen. Der Client leitet weder über Proxy-Umgebungsvariablen um noch folgt er Redirects.

Die Methodik erläutert das semantische Repository-Vergleichsorakel, Hybrid-Sollpfad UTCP, getrennte Discovery und Aufrufzeit, Erfolgsfilter und Quantile, implementierungsspezifische Prozessstarts und mögliche Netzwerkeinflüsse. Aus kleinen Stichproben lassen sich weder verlässliche p95-Aussagen noch allgemeine kausale Protokollvergleiche ableiten.
