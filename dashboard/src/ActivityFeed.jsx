import React, {useEffect, useRef, useState} from 'react';
import './activity.css';

const PATHS = {mcp: 'MCP', utcp: 'UTCP'};
const KINDS = {discovery: 'Discovery', invoke: 'Tool-Aufruf'};
const VARIANTS = {hybrid: 'Hybrid', mcp: 'MCP only', utcp: 'UTCP only'};
const ERRORS = {invalid_parameters: 'ungültige Parameter', not_authorized: 'keine Freigabe', path_unavailable: 'Pfad nicht verfügbar',
  unknown_tool: 'unbekanntes Tool', authentication: 'Authentifizierung', timeout: 'Timeout', unavailable: 'nicht verfügbar',
  not_found: 'nicht gefunden', invalid_response: 'ungültige Antwort', tool_error: 'Tool-Fehler', execution_error: 'Ausführungsfehler',
  write_error: 'Schreibfehler', rate_limited: 'Rate-Limit', aborted: 'abgebrochen'};
const ms = n => new Intl.NumberFormat('de-DE', {maximumFractionDigits: 1}).format(n) + ' ms';

// Live list of tool calls: protocol, running state and duration. Polls a read-only endpoint
// while `active`; deliberately not routed through the serialized live request queue.
export function ActivityFeed({source, active, fetchActivity, intervalMs = 500}) {
  const [snap, setSnap] = useState(null);
  const [failed, setFailed] = useState(false);
  const [now, setNow] = useState(() => performance.now());
  const received = useRef(performance.now());
  const wasActive = useRef(false);
  useEffect(() => {
    let stop = false;
    const load = async () => {
      try {
        const data = await fetchActivity();
        if (stop || !data || !Array.isArray(data.entries)) return;
        received.current = performance.now(); setSnap(data); setFailed(false);
      } catch { if (!stop) setFailed(true); }
    };
    if (active) {
      load();
      const timer = setInterval(load, intervalMs);
      wasActive.current = true;
      return () => { stop = true; clearInterval(timer); };
    }
    load(); // initial state and the final state right after a run ended
    wasActive.current = false;
    return () => { stop = true; };
  }, [active, fetchActivity, intervalMs]);
  const entries = snap && snap.source === source ? snap.entries : [];
  const running = entries.some(e => e.state === 'running');
  useEffect(() => {
    if (!running) return undefined;
    const timer = setInterval(() => setNow(performance.now()), 100);
    return () => clearInterval(timer);
  }, [running]);
  const shown = [...entries].reverse();
  return <section className="activity-feed panel" aria-labelledby={'activity-title-' + source}>
    <div className="activity-head">
      <div><span className="overline">LIVE / AKTIVITÄT</span><h2 id={'activity-title-' + source}>Tool-Aufrufe</h2></div>
      <span className={'activity-live' + (running ? ' on' : '')} role="status">
        <i aria-hidden="true"/>{running ? 'Aufruf läuft' : active ? 'Warte auf Aufruf …' : 'Inaktiv'}
      </span>
    </div>
    {failed && <p className="muted">Aktivitätsfeed gerade nicht erreichbar.</p>}
    {shown.length === 0
      ? <div className="empty">Noch keine Tool-Aufrufe in diesem Lauf.</div>
      : <ol className="activity-list" aria-label="Tool-Aufrufe, neueste zuerst">
        {shown.map(e => {
          const elapsed = e.state === 'running' ? (e.elapsed_ms ?? 0) + Math.max(0, now - received.current) : e.duration_ms;
          return <li key={e.seq} className={'activity-row ' + e.state} data-state={e.state}>
            <span className={'proto ' + (PATHS[e.path] ? e.path : 'none')}>{PATHS[e.path] || 'kein Pfad'}</span>
            <span className="activity-tool">{e.tool_id || 'Tool-Liste laden'}
              <small>{KINDS[e.kind] || e.kind}{e.variant ? ' · ' + (VARIANTS[e.variant] || e.variant) : ''}</small></span>
            <span className={'activity-state ' + e.state}>
              {e.state === 'running' ? <>läuft … {ms(elapsed)}</>
                : e.state === 'ok' ? <>fertig · {ms(elapsed)}</>
                : <>Fehler{e.error ? ': ' + (ERRORS[e.error] || e.error) : ''} · {ms(elapsed)}</>}
            </span>
          </li>;
        })}
      </ol>}
    <p className="muted">Anzeige zur Orientierung, flüchtig im Arbeitsspeicher. Maßgeblich für die Auswertung ist der gespeicherte Benchmark-Bericht.</p>
  </section>;
}
