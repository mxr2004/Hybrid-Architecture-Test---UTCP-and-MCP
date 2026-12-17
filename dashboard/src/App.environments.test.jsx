import React from 'react';
import {beforeEach, describe, expect, it, vi} from 'vitest';
import {act, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {App} from './App';

const ok = data => ({ok:true, status:200, json:async()=>data});
const fail = status => ({ok:false,status,json:async()=>({})});
const status = repo => ({settings:{repository:repo,aihub_base_url:'https://example.test',aihub_model:'model'},GITHUB_TOKEN_vorhanden:true,AIHUB_API_KEY_vorhanden:true});
const deferred = () => {let resolve; const promise=new Promise(r=>resolve=r);return {promise,resolve}};
let calls, current, names, active, overrides;
beforeEach(()=>{
 document.head.innerHTML='<meta name="csrf-token" content="test-csrf">';
 calls=[]; current='old/repo'; names=['Alt','Neu']; active='Alt'; overrides={};
 vi.spyOn(window,'confirm').mockReturnValue(true);
 global.fetch=vi.fn(async(path,opts)=>{
  calls.push({path,opts});
  if(overrides[path])return overrides[path](opts);
  if(path==='/api/live/status')return ok(status(current));
  if(path==='/api/state')return ok({});
  if(path==='/api/live/environments')return ok({environments:names.map(name=>({name})),active,credential_storage:'plaintext'});
  if(path==='/api/live/environments/save'){const {name}=JSON.parse(opts.body);if(!names.includes(name))names.push(name);return ok({});}
  if(path==='/api/live/environments/activate'){active=JSON.parse(opts.body).name;current='new/repo';return ok({});}
  if(path==='/api/live/environments/delete'){const name=JSON.parse(opts.body).name;names=names.filter(x=>x!==name);if(active===name)active=null;return ok({});}
  if(path==='/api/live/config'){current=JSON.parse(opts.body).repository;active=null;return ok({});}
  if(path==='/api/live/config/clear'){current='';active=null;return ok({});}
  if(path==='/api/live/start')return ok({session_id:'session',pending:{repository:'old/repo',title:'pending issue',body:'test'}});
  throw Error('unexpected mocked request '+path);
 });
});
async function setup(){render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Live-Setup'}));await screen.findByText('Alt',{selector:'strong'});await waitFor(()=>expect(screen.getByLabelText(/GitHub-Repository/)).toHaveValue('old/repo'));}
const post = path => calls.filter(x=>x.path===path);
const enter = (label,value) => fireEvent.change(screen.getByLabelText(label==='GitHub-Repository' ? /GitHub-Repository/ : label),{target:{value}});

describe('Environments in App (alle Anfragen gemockt)',()=>{
 it('speichert nur gespeicherte Laufzeit-Konfiguration mit separaten Schlüsseln und CSRF',async()=>{
  await setup();
  expect(screen.getByText(/Setup speichern aktualisiert nur die Laufzeit-Konfiguration/)).toBeInTheDocument();
  expect(screen.getByText(/erneutes Speichern unter demselben Namen/)).toBeInTheDocument();
  expect(screen.getByText(/lokal dauerhaft unverschlüsselt gespeichert/)).toBeInTheDocument();
  enter('GitHub-Repository','changed/repo');enter('Neuer Environment-Name','Test');
  expect(screen.getByRole('button',{name:'Environment speichern'})).toBeDisabled();
  fireEvent.click(screen.getByRole('button',{name:/Setup speichern/}));
  await screen.findByText(/Laufzeit-Setup gespeichert/);await waitFor(()=>expect(screen.getByRole('button',{name:'Environment speichern'})).toBeEnabled());
  enter('GitHub Token für dieses Environment','env-token');enter('AI-Hub API Key für dieses Environment','env-key');
  fireEvent.click(screen.getByRole('button',{name:'Environment speichern'}));
  expect(screen.getByLabelText('GitHub Token für dieses Environment')).toHaveValue('');expect(screen.getByLabelText('AI-Hub API Key für dieses Environment')).toHaveValue('');
  await waitFor(()=>expect(post('/api/live/environments/save')).toHaveLength(1));
  const {opts}=post('/api/live/environments/save')[0];
  expect(JSON.parse(opts.body)).toEqual({name:'Test',setup:{repository:'changed/repo',aihub_base_url:'https://example.test',aihub_model:'model',github_token:'env-token',aihub_api_key:'env-key'}});
  expect(opts.headers['X-Demo-Token']).toBe('test-csrf');expect(opts.credentials).toBe('same-origin');
  await screen.findByRole('option',{name:'Test'});
 });
 it('Aktivierung verwirft Vorschlag, bestätigt Dirty und lädt neues Setup',async()=>{
  render(<App/>);await screen.findByText('API erreichbar');fireEvent.click(screen.getByRole('button',{name:'Live-Agent'}));
  await waitFor(()=>expect(screen.getByRole('button',{name:/Agent starten/})).toBeEnabled());fireEvent.click(screen.getByRole('button',{name:/Agent starten/}));await screen.findByText('pending issue');
  fireEvent.click(screen.getByRole('button',{name:'Live-Setup'}));await screen.findByText('Alt',{selector:'strong'});
  enter('GitHub-Repository','unsaved/repo');enter('Environment auswählen','Neu');
  window.confirm.mockReturnValueOnce(false);fireEvent.click(screen.getByRole('button',{name:'Environment aktivieren'}));expect(post('/api/live/environments/activate')).toHaveLength(0);
  fireEvent.click(screen.getByRole('button',{name:'Environment aktivieren'}));
  await waitFor(()=>expect(screen.getByLabelText(/GitHub-Repository/)).toHaveValue('new/repo'));expect(screen.getByText('Neu',{selector:'strong'})).toBeInTheDocument();
  expect(JSON.parse(post('/api/live/environments/activate')[0].opts.body)).toEqual({name:'Neu'});
  fireEvent.click(screen.getByRole('button',{name:'Live-Agent'}));expect(screen.queryByText('pending issue')).not.toBeInTheDocument();expect(screen.getByRole('button',{name:/Agent fortsetzen/})).toBeDisabled();
 });
 it('ignoriert eine alte Statusantwort nach Aktivierung',async()=>{
  await setup();
  const old=deferred(), activation=deferred();let count=0;
  overrides['/api/live/status']=()=>++count===1?old.promise:Promise.resolve(ok(status('new/repo')));
  overrides['/api/live/environments/activate']=()=>activation.promise;
  fireEvent.click(screen.getByRole('button',{name:'Status aktualisieren'}));
  await waitFor(()=>expect(count).toBe(1));
  enter('Environment auswählen','Neu');fireEvent.click(screen.getByRole('button',{name:'Environment aktivieren'}));
  await act(async()=>old.resolve(ok(status('stale/repo'))));
  await waitFor(()=>expect(post('/api/live/environments/activate')).toHaveLength(1));
  expect(screen.getByLabelText(/GitHub-Repository/)).toHaveValue('old/repo');
  await act(async()=>activation.resolve(ok({})));
  await waitFor(()=>expect(screen.getByLabelText(/GitHub-Repository/)).toHaveValue('new/repo'));
 });
 it('sperrt parallele Aktionen und Eingaben bis der POST abgeschlossen ist',async()=>{
  await setup();const pending=deferred();overrides['/api/live/environments/save']=()=>pending.promise;
  enter('Neuer Environment-Name','X');fireEvent.click(screen.getByRole('button',{name:'Environment speichern'}));
  expect(screen.getByLabelText(/GitHub-Repository/)).toBeDisabled();expect(screen.getByLabelText('Environment auswählen')).toBeDisabled();expect(screen.getByRole('button',{name:'Setup speichern'})).toBeDisabled();
  fireEvent.click(screen.getByRole('button',{name:'Environment speichern'}));await waitFor(()=>expect(post('/api/live/environments/save')).toHaveLength(1));
  await act(async()=>pending.resolve(ok({})));await waitFor(()=>expect(screen.getByLabelText(/GitHub-Repository/)).toBeEnabled());
 });
 it('serialisiert initiale Live-Reads bei exklusivem Backend-Lock, Demo läuft parallel',async()=>{
  const gate=deferred();let locked=false, conflicts=0;
  const original=global.fetch;
  global.fetch=vi.fn(async(path,opts)=>{
   if(!path.startsWith('/api/live/'))return original(path,opts);
   if(locked){conflicts++;return fail(409)}
   locked=true;
   try{
    if(path==='/api/live/status')await gate.promise;
    return await original(path,opts);
   }finally{locked=false}
  });
  render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Live-Setup'}));
  await screen.findByText('API erreichbar');
  await waitFor(()=>expect(locked).toBe(true));
  expect(global.fetch.mock.calls.filter(([path])=>path==='/api/live/environments')).toHaveLength(0);
  await act(async()=>gate.resolve());
  await screen.findByText('Alt',{selector:'strong'});
  expect(conflicts).toBe(0);
  expect(post('/api/live/status')).toHaveLength(1);expect(post('/api/live/environments')).toHaveLength(1);
 });
 it('behebt einen extern verursachten 409 der Liste nur durch explizite Aktualisierung',async()=>{
  overrides['/api/live/environments']=()=>Promise.resolve(fail(409));
  render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Live-Setup'}));
  await screen.findByText(/Environments konnten nicht geladen werden \(HTTP 409\)/);
  expect(screen.queryByText('Noch keine Environments gespeichert.')).not.toBeInTheDocument();
  expect(post('/api/live/environments')).toHaveLength(1);
  delete overrides['/api/live/environments'];
  fireEvent.click(screen.getByRole('button',{name:'Environments aktualisieren'}));
  await screen.findByText('Alt',{selector:'strong'});expect(post('/api/live/environments')).toHaveLength(2);
  expect(calls.filter(x=>x.opts.method==='POST')).toHaveLength(0);
 });
 it('lädt trotz Status-409 die Liste und erlaubt den Status manuell zu korrigieren',async()=>{
  overrides['/api/live/status']=()=>Promise.resolve(fail(409));
  render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Live-Setup'}));
  await screen.findByText(/Live-Status nicht verfügbar \(HTTP 409\)/);
  await screen.findByText('Alt',{selector:'strong'});
  expect(post('/api/live/status')).toHaveLength(1);
  delete overrides['/api/live/status'];fireEvent.click(screen.getByRole('button',{name:'Status aktualisieren'}));
  await waitFor(()=>expect(screen.getByLabelText(/GitHub-Repository/)).toHaveValue('old/repo'));
  expect(screen.queryByText(/Live-Status nicht verfügbar/)).not.toBeInTheDocument();
  expect(post('/api/live/status')).toHaveLength(2);
 });
 it('serialisiert manuelle Aktualisierungen und sendet einen 409-Schreibfehler nicht erneut',async()=>{
  await setup();
  const gate=deferred();overrides['/api/live/status']=()=>gate.promise;
  fireEvent.click(screen.getByRole('button',{name:'Status aktualisieren'}));
  await waitFor(()=>expect(post('/api/live/status')).toHaveLength(2));
  fireEvent.click(screen.getByRole('button',{name:'Environments aktualisieren'}));
  expect(post('/api/live/environments')).toHaveLength(1);
  await act(async()=>gate.resolve(ok(status(current))));
  await waitFor(()=>expect(post('/api/live/environments')).toHaveLength(2));
  await waitFor(()=>expect(screen.getByRole('button',{name:'Environments aktualisieren'})).toBeEnabled());
  overrides['/api/live/environments/save']=()=>Promise.resolve(fail(409));
  enter('Neuer Environment-Name','X');fireEvent.click(screen.getByRole('button',{name:'Environment speichern'}));
  await screen.findByText(/Environment speichern fehlgeschlagen \(HTTP 409\); Ausgang unklar/);
  expect(post('/api/live/environments/save')).toHaveLength(1);
 });
 it('zeigt Ladefehler, blockiert Aktionen und erlaubt manuelles Aktualisieren',async()=>{
  overrides['/api/live/environments']=()=>Promise.resolve(fail(404));
  render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Live-Setup'}));await screen.findByText(/Environments konnten nicht geladen werden \(HTTP 404\)/);
  enter('Neuer Environment-Name','X');expect(screen.getByRole('button',{name:'Environment speichern'})).toBeDisabled();
  delete overrides['/api/live/environments'];fireEvent.click(screen.getByRole('button',{name:'Environments aktualisieren'}));await screen.findByText('Alt',{selector:'strong'});await waitFor(()=>expect(screen.getByRole('button',{name:'Environment speichern'})).toBeEnabled());
 });
 it('zeigt unklaren Schreibausgang mit HTTP-Fehler und entfernt Tokens auch bei Fehler',async()=>{
  await setup();overrides['/api/live/environments/save']=()=>Promise.resolve(fail(500));enter('Neuer Environment-Name','X');enter('GitHub Token für dieses Environment','secret');
  fireEvent.click(screen.getByRole('button',{name:'Environment speichern'}));expect(screen.getByLabelText('GitHub Token für dieses Environment')).toHaveValue('');
  await screen.findByText(/Environment speichern fehlgeschlagen \(HTTP 500\); Ausgang unklar/);expect(screen.getByRole('button',{name:'Environment speichern'})).toBeDisabled();expect(post('/api/live/environments/save')).toHaveLength(1);
 });
 it('löscht nach Bestätigung und aktualisiert die Liste',async()=>{
  await setup();enter('Environment auswählen','Neu');fireEvent.click(screen.getByRole('button',{name:'Environment löschen'}));await waitFor(()=>expect(screen.queryByRole('option',{name:'Neu'})).not.toBeInTheDocument());expect(JSON.parse(post('/api/live/environments/delete')[0].opts.body)).toEqual({name:'Neu'});expect(window.confirm).toHaveBeenCalled();
 });
 it('Laufzeit-Speichern und Löschen aktualisieren jeweils das aktive Environment',async()=>{
  await setup();enter('GitHub-Repository','edited/repo');fireEvent.click(screen.getByRole('button',{name:'Setup speichern'}));
  await waitFor(()=>expect(screen.getByText('Keines',{selector:'strong'})).toBeInTheDocument());expect(post('/api/live/config')).toHaveLength(1);
  expect(post('/api/live/environments').length).toBeGreaterThanOrEqual(2);
  active='Alt';fireEvent.click(screen.getByRole('button',{name:'Environments aktualisieren'}));await screen.findByText('Alt',{selector:'strong'});
  fireEvent.click(screen.getByRole('button',{name:'Setup löschen'}));await waitFor(()=>expect(screen.getByText('Keines',{selector:'strong'})).toBeInTheDocument());
  expect(post('/api/live/config/clear')).toHaveLength(1);expect(post('/api/live/environments').length).toBeGreaterThanOrEqual(4);
 });
 it('Speichern des aktiven Environments verwirft Vorschlag und lädt den Status',async()=>{
  render(<App/>);await screen.findByText('API erreichbar');fireEvent.click(screen.getByRole('button',{name:'Live-Agent'}));await waitFor(()=>expect(screen.getByRole('button',{name:/Agent starten/})).toBeEnabled());fireEvent.click(screen.getByRole('button',{name:/Agent starten/}));await screen.findByText('pending issue');
  fireEvent.click(screen.getByRole('button',{name:'Live-Setup'}));await screen.findByText('Alt',{selector:'strong'});
  overrides['/api/live/environments/save']=()=>{current='updated/repo';return Promise.resolve(ok({}));};enter('Neuer Environment-Name','Alt');fireEvent.click(screen.getByRole('button',{name:'Environment speichern'}));
  await waitFor(()=>expect(screen.getByLabelText(/GitHub-Repository/)).toHaveValue('updated/repo'));expect(post('/api/live/status').length).toBeGreaterThanOrEqual(2);
  fireEvent.click(screen.getByRole('button',{name:'Live-Agent'}));expect(screen.queryByText('pending issue')).not.toBeInTheDocument();expect(screen.getByRole('button',{name:/Agent fortsetzen/})).toBeDisabled();
 });
 it('Löschen des aktiven Environments aktualisiert Status, erhält Dirty-Eingaben und sperrt Live-Aktionen',async()=>{
  await setup();enter('GitHub-Repository','unsaved/repo');enter('Environment auswählen','Alt');
  overrides['/api/live/environments/delete']=()=>{active=null;names=['Neu'];current='backend/repo';return Promise.resolve(ok({}));};
  overrides['/api/live/status']=()=>Promise.resolve(ok({...status(current),GITHUB_TOKEN_vorhanden:false,AIHUB_API_KEY_vorhanden:false}));
  fireEvent.click(screen.getByRole('button',{name:'Environment löschen'}));await screen.findByText('Keines',{selector:'strong'});
  expect(screen.getByLabelText(/GitHub-Repository/)).toHaveValue('unsaved/repo');expect(screen.getAllByText('Nicht vorhanden')).toHaveLength(3);
  enter('Neuer Environment-Name','X');expect(screen.getByRole('button',{name:'Environment speichern'})).toBeDisabled();
  fireEvent.click(screen.getByRole('button',{name:'Live-Agent'}));expect(screen.getByRole('button',{name:/Agent starten/})).toBeDisabled();
 });
 it('Aktivierungsfehler erhält Entwurf und sperrt Aktionen bis zur Prüfung',async()=>{
  await setup();overrides['/api/live/environments/activate']=()=>Promise.resolve(fail(500));
  enter('GitHub-Repository','draft/repo');enter('Environment auswählen','Neu');fireEvent.click(screen.getByRole('button',{name:'Environment aktivieren'}));
  await screen.findByText(/Aktivierung fehlgeschlagen \(HTTP 500\); Ausgang unklar/);expect(screen.getByLabelText(/GitHub-Repository/)).toHaveValue('draft/repo');
  expect(screen.getByRole('button',{name:'Environment aktivieren'})).toBeDisabled();expect(post('/api/live/environments/activate')).toHaveLength(1);
  fireEvent.click(screen.getByRole('button',{name:'Environments aktualisieren'}));await waitFor(()=>expect(screen.getByRole('button',{name:'Environment aktivieren'})).toBeEnabled());
  fireEvent.click(screen.getByRole('button',{name:'Live-Agent'}));expect(screen.getByRole('button',{name:/Agent starten/})).toBeDisabled();
 });
 it('Löschfehler zeigt unklaren Ausgang ohne Wiederholung',async()=>{
  await setup();overrides['/api/live/environments/delete']=()=>Promise.resolve(fail(403));enter('Environment auswählen','Neu');
  fireEvent.click(screen.getByRole('button',{name:'Environment löschen'}));await screen.findByText(/Löschen fehlgeschlagen \(HTTP 403\); Ausgang unklar/);
  expect(post('/api/live/environments/delete')).toHaveLength(1);expect(screen.getByRole('button',{name:'Environment löschen'})).toBeDisabled();
 });
 it('blockiert nach erfolgreicher Aktivierung mit Statusfehler bis Status-Refresh',async()=>{
  await setup();overrides['/api/live/status']=()=>Promise.resolve(fail(503));enter('Environment auswählen','Neu');fireEvent.click(screen.getByRole('button',{name:'Environment aktivieren'}));
  await screen.findByText(/Live-Status nicht verfügbar \(HTTP 503\)/);enter('Neuer Environment-Name','X');expect(screen.getByRole('button',{name:'Environment speichern'})).toBeDisabled();
  delete overrides['/api/live/status'];fireEvent.click(screen.getByRole('button',{name:'Status aktualisieren'}));await waitFor(()=>expect(screen.getByLabelText(/GitHub-Repository/)).toHaveValue('new/repo'));await waitFor(()=>expect(screen.getByRole('button',{name:'Environment speichern'})).toBeEnabled());
 });
});
