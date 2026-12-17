import React, {useState} from 'react';
import {RefreshCw} from 'lucide-react';
import './environments.css';

// The API adapter lives in App; credentials are write-only form inputs.
export function Environments({names = [], activeName = null, credentialStorage = 'unknown', busy = false, dirty = false, loading = false, error = '', onSave, onActivate, onDelete, onRefresh}) {
  const [name, setName] = useState('');
  const [selected, setSelected] = useState('');
  const [githubToken, setGithubToken] = useState('');
  const [aihubKey, setAihubKey] = useState('');
  const available = names.filter(item => typeof item === 'string');
  const selectedName = available.includes(selected) ? selected : '';
  const cleanName = name.trim();

  function save(event) {
    event.preventDefault();
    if (busy || dirty || !cleanName || !onSave) return;
    if (available.includes(cleanName) && !window.confirm(`Environment „${cleanName}“ überschreiben?`)) return;
    const credentials = {github_token: githubToken, aihub_api_key: aihubKey};
    setGithubToken('');
    setAihubKey('');
    setName('');
    onSave(cleanName, credentials);
  }
  function activate() {
    if (busy || !selectedName || selectedName === activeName || !onActivate) return;
    if (dirty && !window.confirm('Ungespeicherte Setup-Änderungen werden verworfen. Environment trotzdem aktivieren?')) return;
    onActivate(selectedName);
  }
  function remove() {
    if (busy || !selectedName || !onDelete) return;
    if (!window.confirm(`Environment „${selectedName}“ dauerhaft löschen?`)) return;
    onDelete(selectedName);
  }

  return <section className="panel environments" aria-labelledby="environments-title">
    <div className="panel-head"><div><span className="overline">LIVE / PERSISTENZ</span><h2 id="environments-title">Gespeicherte Environments</h2></div></div>
    <p className="muted">Ein gespeichertes Setup kann später wieder aktiviert werden. Aktivieren verwirft die aktuelle Sitzung und ausstehende Vorschläge.</p>
    <p className="environment-security" role="note">{credentialStorage === 'plaintext'
      ? 'Achtung: Zugangsdaten werden lokal dauerhaft unverschlüsselt gespeichert. Schütze den Zugriff auf dieses Gerät und die gespeicherten Dateien.'
      : credentialStorage === 'none'
        ? 'Zugangsdaten werden nicht dauerhaft mit dem Environment gespeichert und müssen gegebenenfalls erneut eingegeben werden.'
        : 'Wie Zugangsdaten dauerhaft gespeichert werden, ist noch nicht bestätigt. Keine Verschlüsselung oder Schlüsselbund-Speicherung voraussetzen.'}</p>
    {loading && <p role="status">Environments werden geladen …</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {onRefresh && <button type="button" onClick={onRefresh} disabled={busy || loading}><RefreshCw size={14}/> Environments aktualisieren</button>}
    <p>Aktives Environment: <strong>{loading ? 'Wird geladen …' : error && !names.length ? 'Nicht verfügbar' : activeName || 'Keines'}</strong></p>
    <label className="field"><span>Environment auswählen</span><select value={selectedName} onChange={event => setSelected(event.target.value)} disabled={busy || loading || !available.length}>
      <option value="">Bitte auswählen</option>{available.map(item => <option key={item} value={item}>{item}{item === activeName ? ' (aktiv)' : ''}</option>)}
    </select></label>
    {!loading && !error && !available.length && <p className="muted">Noch keine Environments gespeichert.</p>}
    <div className="button-row"><button type="button" onClick={activate} disabled={busy || loading || !selectedName || selectedName === activeName || !onActivate}>Environment aktivieren</button><button type="button" onClick={remove} disabled={busy || loading || !selectedName || !onDelete}>Environment löschen</button></div>
    <form onSubmit={save}><label className="field"><span>Neuer Environment-Name</span><input value={name} onChange={event => setName(event.target.value)} disabled={busy || loading} autoComplete="off" maxLength={128}/></label>
      <p className="muted">Speichert die zuletzt gespeicherte Laufzeit-Konfiguration dauerhaft unter diesem Namen. Änderungen am bisherigen Environment werden nur durch erneutes Speichern unter demselben Namen übernommen; nach dem Setup-Speichern bei Bedarf erneut aktivieren. {dirty && 'Geändertes Setup zuerst speichern.'}</p>
      <p className="muted">{cleanName && available.includes(cleanName) ? 'Bestehendes Environment: Leere Schlüsselfelder behalten ausschließlich die Schlüssel dieses Ziel-Environments.' : 'Neues Environment: Leere Schlüsselfelder übernehmen keine Schlüssel aus dem aktiven oder einem anderen Environment.'} Schlüssel werden nach dem Absenden aus den Feldern entfernt.</p>
      <label className="field"><span>GitHub Token für dieses Environment</span><input type="password" autoComplete="new-password" value={githubToken} onChange={event => setGithubToken(event.target.value)} disabled={busy || loading}/></label>
      <label className="field"><span>AI-Hub API Key für dieses Environment</span><input type="password" autoComplete="new-password" value={aihubKey} onChange={event => setAihubKey(event.target.value)} disabled={busy || loading}/></label>
      <button className="primary" disabled={busy || loading || dirty || !cleanName || !onSave}>Environment speichern</button>
    </form>
  </section>;
}
