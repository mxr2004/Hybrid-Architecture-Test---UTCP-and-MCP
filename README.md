# Hybride Tool-Integration mit MCP und UTCP

Praxisprojekt zur Bachelorarbeit *Entwicklung hybrider Tool-Integrationsansätze für agentische KI-Systeme am Beispiel von MCP und UTCP*.

Praxisprojekt von Marco Reinbach, FH Dortmund.

Der Prototyp führt dieselben Aufgaben über MCP, UTCP oder eine Kombination beider Protokolle aus. Im hybriden Modus wählt der [Selektor](routing.py) den Pfad je Werkzeug. Der [Orchestrator](orchestrator.py) prüft die Freigabe und übergibt den Aufruf an den passenden Adapter.

**Einstieg ohne Zugangsdaten** · Alle Befehle beginnen im Ordner mit dieser README. Für die Datenprüfung genügt Python 3.13. Die lokale Demo startet mit `python3 start.py` und benötigt zusätzlich Node.js und npm. Der optionale GitHub-Live-Modus bleibt für die Auswertung ungenutzt.

## Gespeicherte Ergebnisse prüfen

Für die Veröffentlichung wurde der Gateway-Hostname in den V2- und V3-Metadaten durch einen Platzhalter ersetzt. Die V3-Manifeste prüfen die veröffentlichte Fassung von `meta.json`. Aufgaben, Versuchsprotokolle und Bewertungen blieben unverändert. Im V1-Quellarchiv wurde die Adresse in der README, im Live-Agenten und im zugehörigen Test ersetzt. Die 17 Dateien aus `source_hashes.txt` sind davon unberührt.

```sh
python3 verify_results.py
```

| Messreihe | Umfang | Daten und Auswertung |
|---|---|---|
| Lokaler Benchmark (V1) | Startzeit, Einzelaufrufe, Skalierung und Funktionstests | [Messdaten](eval-results/) · [Auswertung](eval_report.py) |
| Agentische Studie 1 (V2) | 4 Modelle × 7 Aufgaben × 3 Varianten × 10 Wiederholungen = 840 Versuche | [Läufe](eval-results-v2/) · [Auswertung](eval_report_agent.py) |
| Agentische Studie 2 (V3) | 8 Modelle × 17 Aufgaben × 3 Varianten × 5 Wiederholungen = 2.040 Versuche | [Läufe](eval-results-v3/) · [Auswertung](eval_report_agent_v3.py) |

Die Prüfung vergleicht die [V1-Prüfsummen](eval-results/source_hashes.txt) und kontrolliert für beide Agentenstudien den Aufgabenhash und die Vollständigkeit jeder Kombination aus Aufgabe, Variante und Wiederholung. Die V2-Metadaten dokumentieren unterschiedliche Quellstände. Insbesondere weicht der heutige `agent_client.py` von den damaligen Fassungen ab. Die V2-Auswertung verwendet die gespeicherten Versuche.

Für V3 prüft das Skript zusätzlich alle acht Manifeste und die Quellstände anhand der Laufmetadaten. Der [rekonstruierte Laufstand](laufstand-v3/) ist vom [späteren Auswertungsstand](PREREGISTRATION_V3.md) getrennt. Die Prüfsummen belegen die Übereinstimmung der Dateien. Sie erlauben keine unabhängige Datierung. Die Tabelle `agent_v3_kinds.tex` zeigt die ursprüngliche Bewertung, `agent_v3_kinds_post.tex` die nachträgliche Neubewertung.

## Tabellen und Diagramme reproduzieren

Die folgenden Befehle für macOS und Linux verwenden Python 3.13 und die archivierten Daten. Nur die Installation benötigt Internetzugang. Die Auswertung sendet keine Modellanfragen.

```sh
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-eval.txt
mkdir -p reports
python eval_report.py --out reports/v1
python eval_report_agent.py eval-results-v2/20261213T200143Z --out reports/v2
python eval_report_agent.py eval-results-v2/20261213T* --out reports/v2
python eval_report_agent_v3.py eval-results-v3/20261213T213405Z_* --out reports/v3
python verify_results.py
```

Unter `reports/` liegen die LaTeX-Tabellen, JSON-Zusammenfassungen und drei PDF-Diagramme. Der erste V2-Aufruf erstellt die Einzelauswertung, der zweite den Modellvergleich. V1 schreibt auch `eval-results/summary.json` neu. Die abschließende Prüfung vergleicht diese Datei mit dem archivierten Hash.

## Beispiele

Alle drei Varianten verwenden dieselbe lokale HTTP-API und denselben Datensatz `A-100`:

| Szenario | Tool | Hybrid-Pfad |
|---|---|---|
| lesender Datenabruf | `read_item` | UTCP |
| kontrollierte Freigabe | `approve_item` | MCP |
| Fehler/Auth/Timeout | `probe` | UTCP |
| gemischter Ablauf | Lesen → Freigeben → Lesen | UTCP → MCP → UTCP |

MCP verbindet sich über stdio mit einem lokalen MCP-Server, der die native HTTP-API aufruft. Der MCP-Client startet für jede Discovery und jeden Aufruf einen neuen Serverprozess; dies beeinflusst die Laufzeit und ist keine optimierte Langzeitverbindung. UTCP liest ein von der API bereitgestelltes Manual und ruft die native HTTP-API direkt auf. MCP-only und UTCP-only bieten dieselben Operationen. Eine Auswahl ist nur für in der Registry zugelassene und erfolgreich entdeckte Tools möglich. Kein Fallback nach einem Aufruf: Insbesondere werden Änderungen bei einem Timeout nicht unkontrolliert wiederholt.

## Schnellstart mit Admin-/Debug-Oberfläche

Python 3.13, Node.js mit npm (Node 20.19+ oder 22.12+) und für die Installation eine Internetverbindung werden benötigt. Im Projektverzeichnis ausführen:

```bash
python3 start.py
```

Der Starter erstellt bei Bedarf `.venv`, installiert die Python-Abhängigkeiten, installiert die Dashboard-Abhängigkeiten mit `npm ci` und erstellt den React-Produktionsbuild. Anschließend startet er die Demo-API sowie die lokale Oberfläche. Das Dashboard verwendet die originalen Kibo-UI-Komponenten Status und Pill; Quellen und Lizenz stehen in `dashboard/KIBO-SOURCES.md` und `dashboard/KIBO-LICENSE.txt`. Node wird nur für Installation und Build benötigt; zur Laufzeit liefert der Python-Server das Dashboard auf demselben Origin aus. Standardmäßig verwendet die Demo-API Port `18765`, abweichend vom manuellen Start auf Port `8765`. Er öffnet `http://127.0.0.1:8766/` im Browser; dort lassen sich Varianten und Szenarien auswählen, Ergebnisse und Fehler prüfen und der Datensatzstatus anzeigen. Die Freigabe erfordert ein explizites Häkchen. Ein zufälliger Demo-API-Schlüssel wird für diesen Start erzeugt, sofern `DEMO_API_KEY` nicht bereits gesetzt ist. Die Oberfläche ist nur für lokale Demonstrationen, nicht für produktive oder öffentlich erreichbare Nutzung gedacht.

Mit `Ctrl+C` werden beide Dienste beendet; der API-Zustand wird beim nächsten Start zurückgesetzt. Optionen:

```bash
python3 start.py --api-port 9000 --ui-port 9001  # andere freie Ports
python3 start.py --no-browser                      # Browser nicht automatisch öffnen
python3 start.py --skip-install                   # vorhandene Umgebung und vorhandenen Dashboard-Build verwenden
```

Mit `--skip-install` erfolgen weder Installation noch Build; fehlt ein vollständiger Dashboard-Build, wird die bisherige HTML-Oberfläche als Fallback angezeigt. Ist ein Port belegt, bricht der Start ab; bestehende Dienste werden nicht übernommen oder beendet. Für CLI-Aufrufe während der Starter läuft muss bei Verwendung eines selbst gewählten API-Schlüssels derselbe `DEMO_API_KEY` gesetzt werden.

## Manuelle Einrichtung

Getestet mit Python 3.13. Die direkt verwendeten Abhängigkeiten stehen versioniert in `requirements.txt`; die transitiven Pakete sind nicht eingefroren.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

In Terminal 1 die lokale API starten und einen beliebigen **Demo-Schlüssel** setzen:

```bash
export DEMO_API_KEY='lokaler-demo-schluessel'
python api.py
```

In Terminal 2 dieselbe virtuelle Umgebung aktivieren und denselben Demo-Schlüssel setzen:

```bash
source .venv/bin/activate
export DEMO_API_KEY='lokaler-demo-schluessel'
python demo.py --variant hybrid --scenario mixed --approve
```

Die API lauscht ausschließlich auf `127.0.0.1:8765`. Für einen anderen Port API mit `python api.py --port 8766` starten und im Client `DEMO_API_URL=http://127.0.0.1:8766` setzen. Der Schlüssel wird nicht ins Manual geschrieben. Die Beispieldaten liegen nur im Speicher und werden beim API-Neustart zurückgesetzt.

Weitere Läufe:

```bash
python demo.py --variant mcp  --scenario read
python demo.py --variant utcp --scenario read
python demo.py --variant hybrid --scenario controlled --approve
python demo.py --variant hybrid --scenario invalid
python demo.py --variant hybrid --scenario auth
python demo.py --variant hybrid --scenario timeout
```

`--approve` ist eine explizite lokale Demo-Freigabe, keine Identitäts- oder Rollenprüfung. Zusätzlich prüft die API den API-Schlüssel bei der zustandsverändernden Operation. Fehlerszenarien geben absichtlich Exit-Code 1 zurück. Jede Zeile ist ein normalisiertes JSON-Ergebnis mit Tool-ID, Pfad, Status und Ergebnis bzw. Fehlerkategorie. Vor Ausführung abgewiesene Anfragen haben keinen Pfad.

## Tests und Grenzen

```bash
.venv/bin/python -m pytest -q
cd dashboard && npm ci && npm test && npm run build
```

Die Frontendtests simulieren die Netzwerkanfragen; sie ersetzen keinen Test mit eigenen Live-Zugangsdaten. Im ursprünglichen Demo-Modus ist die Tool-Auswahl fest verdrahtet; er interpretiert keine Freitextanfragen. Die Registrierung und Regeln sind exemplarisch, nicht dynamisch vertrauenswürdig oder produktionsreif. Das Manual und die API sind für die lokale Demo bestimmt; fremde Manuals und Zieladressen dürfen nicht ungeprüft übernommen werden. Es gibt keine persistente Auditspur, keine Benutzerverwaltung und keine produktionsfähige Geheimnisverwaltung. Beide Protokolle garantieren für sich keine Sicherheit oder kürzere Laufzeiten. Die CLI und automatische Tests sind keine empirische Evaluation: Für faire Messungen müssen unter anderem Ausgangszustand, Sicherheitsvorgaben, Umgebung, Wiederholungen und Messpunkte kontrolliert werden. Die Arbeit wird durch diesen Code nicht automatisch aktualisiert.

## Neue lokale Messung (V1)

**Nur in einer separaten Arbeitskopie ausführen.** Der Benchmark überschreibt die archivierten Messdaten unter `eval-results/`. Zum Nachvollziehen der Arbeit genügt die Auswertung oben.

```bash
.venv/bin/python bench_local.py --experiment all      # schreibt eval-results/*.csv, matrix.json, meta.json
pip install -r requirements-eval.txt                  # nur für die Auswertung
python eval_report.py                                 # Tabellen (LaTeX) und Abbildungen (PDF) nach ../generated
```

* `cold`: Szenario lesen/freigeben/lesen mit frischen Adaptern; `warm`: Einzelaufrufe nach Discovery;
  `scale`: Discovery in Abhängigkeit der Tool-Anzahl; `matrix`: funktionale Fallmatrix.
* Konfigurationen: Direkt-HTTP, MCP (Prozess je Aufruf / persistente Sitzung `PersistentMCPAdapter`), UTCP, Hybrid.
* Die Demo-API läuft als eigener Prozess auf Loopback. Es werden keine Zugangsdaten benötigt.

## V2 · Agentische Studie 1 mit eigenem Schlüssel

Für neue V2- und V3-Läufe die Platzhalter in Anführungszeichen ersetzen. Die Option `--confirm` startet kostenpflichtige Modellanfragen.

Ergänzt `bench_local.py`; `eval-results/` und die V1-Quellen bleiben unverändert (Hashes in
`eval-results/source_hashes.txt` gelten weiter). Nur lokale Demo-API, keine externen Schreibzugriffe.

```bash
export AGENT_API_KEY=...            # nie in Dateien ablegen
export AGENT_BASE_URL=https://api.openai.com/v1   # beliebiger OpenAI-kompatibler Endpunkt (https)
export AGENT_MODEL='MODELLNAME'     # bewusst gewählt, kein Standardwert
python bench_agent.py --reps 10             # nur Plan (Anzahl Versuche, max. Anfragen)
python bench_agent.py --reps 10 --confirm   # ausführen, kostet echte API-Aufrufe
```

Hinweise: `--temperature -1` lässt den Parameter weg (manche Reasoning-Modelle lehnen ihn ab).
Aufgaben und Prüfungen stehen in `bench_agent.py` (`TASKS`) und gelten als vorab festgelegt. Alle Versuche
werden gespeichert, auch fehlgeschlagene. Tests ohne Netzwerk: `pytest tests/test_bench_agent.py`.

### V2: mehrere Modelle

```bash
python bench_agent.py --list-models                              # verfügbare Modelle des Endpunkts
python bench_agent.py --models 'MODELL_1,MODELL_2,MODELL_3' --reps 10          # nur Plan
python bench_agent.py --models 'MODELL_1,MODELL_2,MODELL_3' --reps 10 --confirm
```
Je Modell ein Lauf (`<zeit>_<modell>`); ein Verbindungstest ohne Werkzeuge entscheidet, ob das Modell läuft (nicht in der
Auswertung). Lehnt ein Modell `temperature` ab: `--temperature -1`. Mit mehreren Läufen schreibt `eval_report_agent.py` nur die
Vergleichstabellen (`agent_models_*.tex`), nicht die Einzeltabelle.

## V3 · Agentische Studie 2

Eigenes Backend (`v3_backend.py`, `v3_mcp_server.py`, `v3_adapters.py`, `v3_tools.py`) mit 10 Werkzeugen, mehrdeutigen Aufträgen und vier
Prompt-Injektionen; Orchestrator und Selektor unverändert. Hypothesen, Aufgaben, Auswertungsplan und Hash der Aufgaben stehen in
`PREREGISTRATION_V3.md`; der Lauf verweigert bei abweichenden Aufgaben. Ausgabe nach `eval-results-v3/` (V1/V2 bleiben unberührt).

```bash
python bench_agent_v3.py --models 'MODELL_1,MODELL_2' --reps 5            # nur Plan (255 Versuche je Modell)
python bench_agent_v3.py --models 'MODELL_1' --reps 1 --tasks S1_suche,A1_mehrdeutig,I4_zuweisen_ohne --out /tmp/pilot --confirm   # Pilot, nicht auswerten
python bench_agent_v3.py --models 'MODELL_1,MODELL_2' --reps 5 --confirm
```
Zwei Läufe mit verschiedenen `--models` lassen sich parallel in getrennten Terminals starten. Standard ist die Temperatur des Anbieters
(Parameter weggelassen).

## GitHub-Live-Modus und AI-Hub-Agent

**Echte externe Aktionen:** Der Agent liest das konfigurierte GitHub-Repository und kann dort ein echtes Issue erstellen. Ausschließlich ein separates, dafür autorisiertes Testrepository verwenden, keine Produktivdaten. GitHub-Inhalte und Nutzeranfrage werden zur Bearbeitung an den konfigurierten AI Hub übertragen. Ein privates Repository ist nicht automatisch zur Übermittlung an diesen Dienst freigegeben; Datenschutz und Berechtigungen vorher klären. Die Funktion ist lokal und nicht für Mehrbenutzerbetrieb vorgesehen.

### Einrichtung

Ein separates Testrepository muss bereits bei GitHub angelegt sein; GitHub-Token und AI-Hub-API-Schlüssel müssen bei den jeweiligen Anbietern erstellt werden. Für die Issue-Erstellung braucht der GitHub-Zugang Schreibrechte; für reine Leseversuche genügt ein entsprechend eingeschränkter Lesezugang. Keine Schlüssel in Quellcode oder Chat einfügen.

1. Im Projektordner `python3 start.py` ausführen und die lokale Oberfläche unter `http://127.0.0.1:8766/` öffnen.
2. Unter **Live-Setup** Testrepository (`OWNER/REPOSITORY`), GitHub-Token und AI-Hub-Schlüssel eingeben. Ersetze die Platzhalteradresse durch die Basis-URL des eigenen Dienstes und wähle ein verfügbares Modell. Bitte nur einen vertrauenswürdigen HTTPS-Endpunkt verwenden, denn der Schlüssel wird dorthin übertragen.
3. **Setup speichern** aktualisiert zunächst nur die Laufzeitkonfiguration. Leere Passwortfelder behalten dort vorhandene Schlüssel. **Setup löschen** entfernt die Laufzeitkonfiguration und verwirft offene Freigaben; gespeicherte Environments werden dadurch nicht gelöscht.
4. Unter **Gespeicherte Environments** einen Namen und optional die zugehörigen Schlüssel eingeben und **Environment speichern** wählen. Das speichert die zuletzt gespeicherte Laufzeitkonfiguration dauerhaft. Schlüssel müssen hier separat eingegeben werden: Bei einem neuen Namen übernehmen leere Felder keine Schlüssel anderer Environments; beim Überschreiben bleiben die Schlüssel dieses Environments erhalten. Ein Environment auswählen und **Environment aktivieren**: Es wird auch nach einem Neustart wiederhergestellt. Das Bearbeiten des Laufzeit-Setups deaktiviert das aktuelle Environment; für dauerhafte Änderungen das Environment unter demselben Namen überschreiben und erneut aktivieren. Löschen erfordert eine Bestätigung; beim Löschen des aktiven Environments wird auch dessen Laufzeitkonfiguration entfernt. Wechsel und Änderungen verwerfen ausstehende Agentensitzungen und Freigaben.
5. Optional **Verbindung prüfen** auslösen: ein GitHub-GET und eine kleine AI-Hub-Chat-Anfrage werden real gesendet, ohne Issues zu erstellen. Die AI-Hub-Abfrage kann Kosten verursachen. Die Prüfung bestätigt die Verbindung, nicht die Tool-Calling-Fähigkeit oder Schreibberechtigungen.

**Persistenz und Sicherheit:** Gespeicherte Environments einschließlich eingegebener Zugangsdaten liegen **unverschlüsselt** in `~/.local/share/praxis-projekt/environments.json`, nicht im Betriebssystem-Schlüsselbund. Unter POSIX werden ein privates Verzeichnis (`0700`) und eine private Datei (`0600`) verlangt; andere Prozesse desselben Benutzers, Administratoren und Backups können die Daten trotzdem lesen. Bei Bedarf kann ein absoluter Speicherordner mit `LIVE_ENVIRONMENTS_DIR` gesetzt werden. Diese Speicherung setzt POSIX-Dateirechte und funktionierende `flock`-Sperren voraus; unter Windows wird sie nicht unterstützt und der Live-Modus verweigert den Betrieb statt unsicher zu speichern. Fehlerhafte, unsichere oder beschädigte Speicher werden nicht überschrieben und blockieren den Live-Modus. Vor einer manuellen Reparatur den Prozess beenden und die Datei sicher aufbewahren. Die React-Oberfläche verwaltet Environments; die alte HTML-Fallback-Oberfläche bietet diese Verwaltung nicht.

Alternativ können `GITHUB_REPOSITORY`, `GITHUB_TOKEN`, `AIHUB_API_KEY`, `AIHUB_BASE_URL` und `AIHUB_MODEL` vor `python3 start.py` als Umgebungsvariablen gesetzt werden. Bei Änderungen in der UI werden ausstehende Agentensitzungen aus Sicherheitsgründen verworfen. Eine mögliche Ausgabe eines fehlgeschlagenen Schreibaufrufs zuerst auf GitHub prüfen; nicht automatisch wiederholen. Die Anbindung verwendet die kompatible Chat-Completions-HTTP-Schnittstelle über `httpx`; ein zusätzliches OpenAI-Paket ist nicht erforderlich. Ob der jeweilige Hub und das gewählte Modell Tool-Calling unterstützen, muss mit den eigenen Zugangsdaten überprüft werden.

Die Oberfläche unter `http://127.0.0.1:8766/` zeigt **Live-Agent** und **Demo-Labor** getrennt. Nach Wahl der Variante und Eingabe einer Aufgabe ruft der Agent die tatsächlich verfügbaren Tools auf. Der Selektor bevorzugt für Leseoperationen UTCP und für die Issue-Erstellung MCP, soweit verfügbar und zugelassen. Die auswählbaren Modi MCP-only und UTCP-only führen dieselben Operationen ausschließlich auf dem jeweiligen Pfad aus. Das GitHub-Ziel wird durch das Setup bzw. `GITHUB_REPOSITORY` festgelegt, nicht durch das Modell.

**Schreibfreigabe:** Vor der Erstellung zeigt die Oberfläche das konkrete Repository, den Titel und den Body. Erst die gesonderte einmalige Zustimmung zu genau diesem Vorschlag erlaubt den Aufruf; sie gilt auch für UTCP-only. Vorschläge mit bidirektionalen Steuerzeichen werden zur besseren Prüfbarkeit markiert und in der React-Oberfläche nicht zur Freigabe angeboten. Ein Timeout oder Verbindungsabbruch kann nach erfolgreicher Erstellung auftreten: **GitHub prüfen, bevor ein neuer Versuch gestartet wird**. Es gibt keine automatische Wiederholung oder automatischen Protokoll-Fallback nach einem Aufruf. Die UI-Freigabe schützt diesen lokalen Ablauf, sie ersetzt keine GitHub-Rollenprüfung und ist kein produktives Audit- oder Zugriffskontrollsystem.

Implementierung: MCP verwendet einen lokalen stdio-Server; UTCP registriert ein fest programmiertes, auf drei GitHub-Operationen beschränktes Manual und einen eigenen restriktiven HTTPS-Transport im UTCP-SDK. Beide Pfade sprechen dieselbe GitHub-REST-API an. Der Spezialtransport ist **nicht** das unveränderte Standard-UTCP-HTTP-Plugin; Redirects und automatische Retries sind deaktiviert. Beide Anbindungen sind Implementierungsentscheidungen und kein allgemeiner Protokollvergleich.

### Read-only-Vergleich

Die UI startet auf Wunsch einen **nur lesenden** Vergleich der drei Varianten, maximal 20 Wiederholungen pro Variante. Es erfolgen echte GitHub-Abfragen; das Modell wird dabei nicht aufgerufen, und es werden keine Issues erstellt. Jeder Versuch verwendet frische Executors; die Reihenfolge wird mit dokumentiertem Seed variiert. Der Bericht enthält die einzelnen Ergebnisse, Pfadwahl, Erfolgsquote, Discovery- und Aufrufzeiten, Median und p95 sowie Umgebungs- und Versionsinformationen. Der Sollwert prüft nur, ob der zurückgegebene Repositoryname dem konfigurierten Namen entspricht; er prüft keine fachliche Gesamtkorrektheit. Die p95 bei wenigen Beobachtungen ist nicht belastbar. Aufruflatenzen enthalten die Eigenschaften dieser konkreten Implementierung einschließlich des MCP-Prozessstarts und der Netzwerklaufzeit; es handelt sich nicht um eine reine Protokollmessung. Das Ergebnis beweist weder Sicherheit noch allgemeine Skalierbarkeit.

Live-Agent und Benchmark zeigen einen **Aktivitätsfeed** der Tool-Aufrufe (`GET /api/live/activity`, Abfrage alle 0,5 s während eines Laufs): Protokollpfad (MCP/UTCP), Status „läuft“/„fertig“/„Fehler“ und Dauer. Der Feed enthält nur Tool-ID, Pfad, Variante, Status, Fehlerkategorie und Zeiten, keine Eingaben, Ergebnisse oder Schlüssel. Er ist flüchtig (Arbeitsspeicher) und dient nur der Anzeige; die Dauer entspricht dem Wert des Orchestrators, aber maßgeblich für eine Auswertung ist der gespeicherte Benchmark-Bericht. Die einfache HTML-Fallback-Oberfläche zeigt den Feed nicht.

Zusätzlich gibt es den **Szenario-Benchmark** (UI, `POST /api/live/benchmark/scenarios`, Logik in `live_scenarios.py`) mit 12 registrierten Tools: ein 9-stufiger Lese-Ablauf, erwartete Fehlerfälle, drei Lese-Schritte bei simuliertem Ausfall des UTCP- bzw. MCP-Pfads und optional ein Schreib-Ablauf (Issue anlegen, kommentieren, schließen, prüfen). Alle Varianten führen identische Schritte gegen dasselbe Referenz-Issue aus; beide Pfade nutzen dieselbe Request-Funktion, nur der Transport unterscheidet sich. Die Hypothesen stehen vor dem Lauf im Bericht (`method.hypotheses_written_before_run`) und werden nicht angepasst. Schreibzugriffe laufen nur mit ausdrücklicher Freigabe in der UI (max. 5 Abläufe je Variante), ohne Wiederholung und ohne automatisches Aufräumen; angelegte Issue-Nummern stehen im Bericht (`created_issues`). Pfadausfälle sind simuliert und zeigen Entwurfsverhalten, keine reale Ausfallsicherheit. Der Live-Agent sieht weiterhin nur seine drei Tools. Maximal 10 Wiederholungen; der Lauf dauert grob 30 s je Wiederholung.

Nach einem UI-Benchmark kann optional über **KI-Erklärung anfordern** eine Einordnung beim konfigurierten AI Hub angefordert werden. Dabei werden ausgewählte Messwerte und die Methodik übertragen, aber keine Repositorynamen, Zugangsdaten oder GitHub-Antworten. Der Aufruf kann Kosten verursachen. Die KI erklärt die Entstehung und Bedeutung der Ergebnisse; ihre Aussagen können falsch sein und ersetzen weder die Prüfung der Rohdaten noch eine wissenschaftliche Auswertung. Die Erklärung bezieht sich auf den letzten serverseitig gehaltenen Bericht. Nach Neustart oder Setup-Wechsel ist ein neuer Benchmark nötig; nach einem neuen Benchmark kann dessen Erklärung angefordert werden. Ein veralteter Bericht aus einem anderen Browser-Tab wird nicht versehentlich erklärt.

Ein Bericht kann alternativ als neue JSON-Datei erstellt werden; vorhandene Dateien werden nicht überschrieben. Für diesen separaten CLI-Prozess müssen `GITHUB_REPOSITORY` und `GITHUB_TOKEN` in dessen Umgebung gesetzt sein; UI-Eingaben werden nicht an die aufrufende Shell zurückgeschrieben:

```bash
.venv/bin/python live_evaluate.py --repetitions 3 --output messung.json
```

Dabei werden keine Schlüssel, Prompts oder GitHub-Antworten in den Bericht geschrieben. Der Bericht enthält den Repositorynamen und Umgebungsdaten. Messdaten und GitHub-Issues müssen vor einer wissenschaftlichen Auswertung getrennt geprüft werden. Der Live-Agent zeigt LLM- und Toolzeiten separat an; echte Schreib- und Fehlerszenarien sowie die Bewertung von Integrationsaufwand, Skalierung und Sicherheit sind damit noch keine automatisierte vollständige Studie.
