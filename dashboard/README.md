# Protocol Lab Dashboard

React/Vite frontend for the existing Python server. Build locally with Node 22.12+ and the checked-in lockfile:

```sh
npm ci
npm test
npm run build
```

The server serves `dist/` and substitutes `__CSRF_TOKEN__` in `index.html`; API calls are same-origin. Standalone Vite does not provide the Python API or CSRF substitution. The UI reads live status and environments on startup. Live requests from this dashboard instance are serialized because the backend uses an exclusive lock; demo requests remain independent. A 409 can still occur if another client holds the lock: use “Status aktualisieren” or “Environments aktualisieren” to retry reads manually. Writes are never automatically retried; if their outcome is unclear, inspect the current state (and GitHub for approvals) before taking further action. Tests mock all fetches. No browser storage is used. Full Kibo source provenance and license are in `KIBO-SOURCES.md` and `KIBO-LICENSE.txt`.

The optional, user-initiated benchmark explanation uses the `report_id` returned alongside `report` by the benchmark: `POST /api/live/benchmark/explain` with `{report_id}`, expecting `{explanation: string}`. The server rejects stale report IDs, including when another client has replaced the last report. The frontend does not request an explanation without a valid report ID; a new benchmark or setup change clears the displayed report and explanation. The explanation is rendered as plain text, not HTML.
