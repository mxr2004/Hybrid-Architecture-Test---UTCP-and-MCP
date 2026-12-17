import React, {useState} from 'react';
import {Play} from 'lucide-react';
import './scenario.css';

const VARIANTS = {mcp: 'MCP only', utcp: 'UTCP only', hybrid: 'Hybrid'};
const fmt = n => typeof n === 'number' && Number.isFinite(n) ? new Intl.NumberFormat('de-DE', {maximumFractionDigits: 1}).format(n) : '—';
const pathText = paths => Object.entries(paths || {}).map(([k, v]) => `${k.toUpperCase()} ${v}`).join(', ') || '—';
const errText = errors => Object.entries(errors || {}).map(([k, v]) => `${k} ${v}`).join(', ');

export function ScenarioBenchmark({busy, disabled, onRun, onExport, report, error}) {
  const [reps, setReps] = useState('3');
  const [allowWrites, setAllowWrites] = useState(false);
  const [writeReps, setWriteReps] = useState('2');
  const repsOk = Number.isInteger(+reps) && +reps >= 1 && +reps <= 10;
  const writeOk = !allowWrites || (Number.isInteger(+writeReps) && +writeReps >= 1 && +writeReps <= 5);
  const submit = e => { e.preventDefault(); if (repsOk && writeOk) onRun({repetitions: +reps, write_repetitions: allowWrites ? +writeReps : 0, allow_writes: allowWrites}); };
  const scenarios = report?.summary ? Object.keys(report.summary) : [];
  return <section className="panel scenario" aria-labelledby="scenario-title">
    <div className="panel-head"><div><span className="overline">ERWEITERT / 12 TOOLS</span><h2 id="scenario-title">Szenario-Benchmark</h2></div></div>
    <p className="muted">Mehrstufige Abläufe, erwartete Fehlerfälle, simulierte Pfadausfälle und optional ein Schreib-Ablauf. Alle Varianten führen identische Schritte aus. Kein LLM. Die Hypothesen stehen vor dem Lauf im Bericht und werden nicht angepasst; ein widersprechendes Ergebnis wird so berichtet.</p>
    <form onSubmit={submit}>
      <label className="field"><span>Wiederholungen / Variante (1–10)</span>
        <input type="number" min="1" max="10" value={reps} onChange={e => setReps(e.target.value)} disabled={busy}/></label>
      <label className="check"><input type="checkbox" checked={allowWrites} onChange={e => setAllowWrites(e.target.checked)} disabled={busy}/>
        Schreibzugriffe auf das GitHub-Testrepository ausdrücklich erlauben</label>
      {allowWrites && <div className="callout warning"><div>
        <strong>Echte Änderungen</strong>
        <p>Pro Wiederholung und Variante wird ein Issue angelegt, kommentiert und geschlossen. Es gibt keine automatische Wiederholung und kein automatisches Aufräumen; angelegte Issue-Nummern stehen im Bericht. Das Token braucht Schreibrechte.</p>
        <label className="field"><span>Schreib-Abläufe / Variante (1–5)</span>
          <input type="number" min="1" max="5" value={writeReps} onChange={e => setWriteReps(e.target.value)} disabled={busy}/></label>
      </div></div>}
      <button className="primary" disabled={busy || disabled || !repsOk || !writeOk}><Play size={14}/>{busy ? 'Szenarien laufen …' : 'Szenarien ausführen'}</button>
      <p className="muted">Die Dauer wächst mit der Wiederholungszahl (grob 30 s pro Wiederholung). Der Lauf kann einige Minuten dauern; den Fortschritt zeigt der Aktivitätsfeed.</p>
    </form>
    {error && <p role="alert" className="error">{error}</p>}
    {report?.summary && <>
      <div className="scenario-table-wrap"><table className="scenario-table">
        <caption>Ergebnis je Szenario und Variante ({report.timestamp_utc})</caption>
        <thead><tr><th scope="col">Szenario</th><th scope="col">Variante</th><th scope="col">Läufe OK</th>
          <th scope="col">Gesamt Median (ms)</th><th scope="col">Discovery Median (ms)</th><th scope="col">Summe Aufrufe Median (ms)</th><th scope="col">Pfade (Schritte)</th><th scope="col">Fehler</th></tr></thead>
        <tbody>{scenarios.flatMap(id => Object.entries(report.summary[id]).map(([v, s], i) =>
          <tr key={id + v}>{i === 0 && <th scope="rowgroup" rowSpan={Object.keys(report.summary[id]).length}>{report.method?.scenarios?.[id] || id}</th>}
            <td>{VARIANTS[v] || v}</td><td>{s.runs_ok}/{s.runs}</td><td>{fmt(s.total_ms?.median)}</td><td>{fmt(s.discovery_ms?.median)}</td>
            <td>{fmt(s.invoke_ms_sum?.median)}</td><td>{pathText(s.paths)}</td><td>{errText(s.errors) || '—'}</td></tr>))}</tbody>
      </table></div>
      <div className="measurement-note">Zeiten nur aus vollständig erfolgreichen Läufen; Fehlschläge zählen in „Läufe OK“. Pfadausfälle sind simuliert und zeigen Entwurfsverhalten, keine gemessene Ausfallsicherheit. Zeiten enthalten Prozessstart und Netzwerk dieser Implementierung. Kleine Stichproben erlauben keine belastbaren Tail-Aussagen.</div>
      {report.created_issues?.length > 0 && <p className="muted">Angelegte Issues (nicht automatisch aufgeräumt): {report.created_issues.map(n => '#' + n).join(', ')}</p>}
      <details><summary>Vorab festgelegte Hypothesen</summary><ul>{(report.method?.hypotheses_written_before_run || []).map(h => <li key={h}>{h}</li>)}</ul></details>
      <button type="button" onClick={onExport}>Szenario-Bericht als JSON speichern</button>
    </>}
  </section>;
}
