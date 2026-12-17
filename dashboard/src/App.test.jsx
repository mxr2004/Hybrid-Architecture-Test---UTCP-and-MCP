import React from 'react';
import {describe,it,expect,vi,beforeEach} from 'vitest';
import {render,screen,fireEvent,waitFor} from '@testing-library/react';
import {App} from './App';

const response = data => ({ok:true,status:200,json:async()=>data});
let calls;
beforeEach(()=>{
 document.head.innerHTML='<meta name="csrf-token" content="test-csrf">'; calls=[];
 global.fetch=vi.fn(async(path,opts)=>{calls.push([path,opts]);
  if(path==='/api/live/status')return response({settings:{repository:'lab/repo',aihub_base_url:'https://example.test',aihub_model:'test'},GITHUB_TOKEN_vorhanden:true,AIHUB_API_KEY_vorhanden:true,GITHUB_REPOSITORY_vorhanden:true});
  if(path==='/api/state')return response({data:{state:'ready'}});
  if(path==='/api/live/start')return response({status:'pending',session_id:'secret-session',pending:{repository:'lab/repo',title:'Exact title',body:'Exact body'}});
  if(path==='/api/live/approve')return response({status:'completed',answer:'ok'});
  if(path==='/api/live/benchmark')return response({report:{summary:{hybrid:{success_rate:1,invoke_ms:{median:12,p95:12,samples:1}}},trials:[]},report_id:'report_123'});
  if(path==='/api/live/benchmark/explain')return response({explanation:'Einordnung der Messung.'});
  if(path==='/api/live/environments')return response({environments:[{name:'test-env'}],active:null,credential_storage:'none'});
  if(path==='/api/live/environments/activate')return response({status:'activated'});
  if(path==='/api/live/config')return response({status:'saved'});
  if(path==='/api/run')return response({status:'ok'});
  throw Error('Unexpected mocked request '+path);
 });
});
async function nav(name){fireEvent.click(screen.getByRole('button',{name}));}

describe('critical flows (all network mocked)',()=>{
 it('sends CSRF and explicitly consumes the displayed proposal once',async()=>{
  render(<App/>);await screen.findByText('API erreichbar'); await nav('Live-Agent');
  fireEvent.click(screen.getByRole('button',{name:/Agent starten/}));
  await screen.findByText('Exact title');expect(screen.getByText('lab/repo')).toBeInTheDocument();expect(screen.getByText('Exact body')).toBeInTheDocument();
  expect(screen.queryByText('secret-session')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button',{name:/Diesem Issue ausdrücklich zustimmen/}));
  await waitFor(()=>expect(calls.filter(([p])=>p==='/api/live/approve')).toHaveLength(1));
  expect(screen.queryByRole('button',{name:/Diesem Issue ausdrücklich zustimmen/})).not.toBeInTheDocument();
  const opts=calls.find(([p])=>p==='/api/live/approve')[1];expect(opts.headers['X-Demo-Token']).toBe('test-csrf');expect(opts.headers['Content-Type']).toBe('application/json');expect(JSON.parse(opts.body)).toEqual({session_id:'secret-session'});
 });
 it('blocks proposals containing bidi controls and makes those characters visible',async()=>{
  const original=global.fetch;
  global.fetch=vi.fn((path,opts)=>path==='/api/live/start' ? Promise.resolve(response({status:'pending',session_id:'fake',pending:{repository:'lab/repo',title:'abc\u202Etxt',body:'safe'}})) : original(path,opts));
  render(<App/>);await screen.findByText('API erreichbar');await nav('Live-Agent');fireEvent.click(screen.getByRole('button',{name:/Agent starten/}));
  await screen.findByText('abc⟦U+202E⟧txt');expect(screen.getByRole('button',{name:/Diesem Issue ausdrücklich zustimmen/})).toBeDisabled();
 });
 it('setup edits invalidate a pending session and clear password fields immediately on submit',async()=>{
  render(<App/>);await screen.findByText('API erreichbar');await nav('Live-Agent');fireEvent.click(screen.getByRole('button',{name:/Agent starten/}));await screen.findByText('Exact title');
  await nav('Live-Setup');const token=screen.getByLabelText('GitHub Token');fireEvent.change(token,{target:{value:'my-secret'}});expect(token).toHaveValue('my-secret');
  await nav('Live-Agent');expect(screen.queryByText('Exact title')).not.toBeInTheDocument();expect(screen.getByRole('button',{name:/Agent starten/})).toBeDisabled();
  await nav('Live-Setup');fireEvent.click(screen.getByRole('button',{name:/Setup speichern/}));expect(screen.getByLabelText('GitHub Token')).toHaveValue('');await waitFor(()=>expect(calls.some(([p])=>p==='/api/live/config')).toBe(true));
 });
 it('renders only returned benchmark data and labels tool latency',async()=>{
  render(<App/>);await screen.findByText('API erreichbar');await nav('Benchmark');fireEvent.click(screen.getByRole('button',{name:/Benchmark starten/}));await screen.findByText('Tool-Aufruf · Median');expect(screen.getByText('12')).toBeInTheDocument();expect(screen.getByText(/nicht auf LLM-Latenz/)).toBeInTheDocument();
 });
 it('requests an explanation only on user action, with disclosure and plain text rendering',async()=>{
  const html='<img src=x onerror="alert(1)">\nNur Text';
  const original=global.fetch;
  global.fetch=vi.fn((path,opts)=>path==='/api/live/benchmark/explain'?(calls.push([path,opts]),Promise.resolve(response({explanation:html}))):original(path,opts));
  const {container}=render(<App/>);await screen.findByText('API erreichbar');await nav('Benchmark');
  expect(screen.queryByRole('button',{name:/KI-Erklärung anfordern/})).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button',{name:/Benchmark starten/}));
  const button=await screen.findByRole('button',{name:/KI-Erklärung anfordern/});
  expect(screen.getByText(/Benchmarkergebnisse an den konfigurierten KI-Anbieter gesendet/)).toBeInTheDocument();
  expect(screen.getByText(/können Kosten entstehen/)).toBeInTheDocument();
  expect(calls.filter(([p])=>p==='/api/live/benchmark/explain')).toHaveLength(0);
  fireEvent.click(button);await screen.findByText((content)=>content.includes('<img src=x onerror='));
  expect(container.querySelector('img')).toBeNull();
  const opts=calls.find(([p])=>p==='/api/live/benchmark/explain')[1];
  expect(opts.method).toBe('POST');expect(opts.credentials).toBe('same-origin');expect(opts.headers['X-Demo-Token']).toBe('test-csrf');expect(JSON.parse(opts.body)).toEqual({report_id:'report_123'});
 });
 it('serializes explanation requests and resets the explanation on a new benchmark',async()=>{
  let resolveExplain;const original=global.fetch;
  global.fetch=vi.fn((path,opts)=>path==='/api/live/benchmark/explain'?(calls.push([path,opts]),new Promise(resolve=>{resolveExplain=resolve})):original(path,opts));
  render(<App/>);await screen.findByText('API erreichbar');await nav('Benchmark');fireEvent.click(screen.getByRole('button',{name:/Benchmark starten/}));
  const button=await screen.findByRole('button',{name:/KI-Erklärung anfordern/});fireEvent.click(button);fireEvent.click(button);
  await waitFor(()=>expect(resolveExplain).toBeDefined());expect(calls.filter(([p])=>p==='/api/live/benchmark/explain')).toHaveLength(1);
  expect(screen.getByRole('button',{name:/Erklärung wird angefordert/})).toBeDisabled();expect(screen.getByRole('button',{name:/Messung läuft/})).toBeDisabled();
  resolveExplain(response({explanation:'Vorherige Erklärung'}));await screen.findByText('Vorherige Erklärung');
  fireEvent.click(screen.getByRole('button',{name:/Benchmark starten/}));expect(screen.queryByText('Vorherige Erklärung')).not.toBeInTheDocument();await screen.findByRole('button',{name:/KI-Erklärung anfordern/});
 });
 it('displays failures and malformed explanations without automatic retries, keeping benchmark results',async()=>{
  let attempt=0;const original=global.fetch;
  global.fetch=vi.fn((path,opts)=>path==='/api/live/benchmark/explain'?(calls.push([path,opts]),Promise.resolve(++attempt===1?{ok:false,status:404}:response({explanation:{text:'wrong'}}))):original(path,opts));
  render(<App/>);await screen.findByText('API erreichbar');await nav('Benchmark');fireEvent.click(screen.getByRole('button',{name:/Benchmark starten/}));
  fireEvent.click(await screen.findByRole('button',{name:/KI-Erklärung anfordern/}));await screen.findByText(/KI-Erklärung nicht verfügbar/);
  expect(calls.filter(([p])=>p==='/api/live/benchmark/explain')).toHaveLength(1);expect(screen.getByText('12')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button',{name:/KI-Erklärung anfordern/}));await screen.findByText(/KI-Erklärung nicht verfügbar/);
  expect(calls.filter(([p])=>p==='/api/live/benchmark/explain')).toHaveLength(2);expect(screen.queryByText('wrong')).not.toBeInTheDocument();
 });
 it('does not send an explanation request when the benchmark response has no valid report ID',async()=>{
  const original=global.fetch;
  global.fetch=vi.fn((path,opts)=>path==='/api/live/benchmark'?(calls.push([path,opts]),Promise.resolve(response({report:{summary:{},trials:[]},report_id:'invalid id'}))):original(path,opts));
  render(<App/>);await screen.findByText('API erreichbar');await nav('Benchmark');fireEvent.click(screen.getByRole('button',{name:/Benchmark starten/}));
  expect(await screen.findByText(/Keine gültige Berichts-ID/)).toBeInTheDocument();const button=screen.getByRole('button',{name:/KI-Erklärung anfordern/});expect(button).toBeDisabled();fireEvent.click(button);expect(calls.filter(([p])=>p==='/api/live/benchmark/explain')).toHaveLength(0);
 });
 it('reports a stale report ID conflict and does not retry',async()=>{
  const original=global.fetch;
  global.fetch=vi.fn((path,opts)=>path==='/api/live/benchmark/explain'?(calls.push([path,opts]),Promise.resolve({ok:false,status:409})):original(path,opts));
  render(<App/>);await screen.findByText('API erreichbar');await nav('Benchmark');fireEvent.click(screen.getByRole('button',{name:/Benchmark starten/}));
  fireEvent.click(await screen.findByRole('button',{name:/KI-Erklärung anfordern/}));expect(await screen.findByText(/Bericht ist serverseitig nicht mehr aktuell/)).toBeInTheDocument();expect(calls.filter(([p])=>p==='/api/live/benchmark/explain')).toHaveLength(1);
 });
 it('uses the ID from the most recent benchmark',async()=>{
  let run=0;const original=global.fetch;
  global.fetch=vi.fn((path,opts)=>path==='/api/live/benchmark'?(calls.push([path,opts]),Promise.resolve(response({report:{summary:{},trials:[]},report_id:'run_'+(++run)}))):original(path,opts));
  render(<App/>);await screen.findByText('API erreichbar');await nav('Benchmark');fireEvent.click(screen.getByRole('button',{name:/Benchmark starten/}));
  await screen.findByRole('button',{name:/KI-Erklärung anfordern/});fireEvent.click(screen.getByRole('button',{name:/Benchmark starten/}));
  await waitFor(()=>expect(calls.filter(([p])=>p==='/api/live/benchmark')).toHaveLength(2));await waitFor(()=>expect(screen.getByRole('button',{name:/KI-Erklärung anfordern/})).toBeEnabled());fireEvent.click(screen.getByRole('button',{name:/KI-Erklärung anfordern/}));
  await screen.findByText('Einordnung der Messung.');expect(JSON.parse(calls.find(([p])=>p==='/api/live/benchmark/explain')[1].body)).toEqual({report_id:'run_2'});
 });
 it('exports the displayed report unchanged as JSON file',async()=>{
  const report={timestamp_utc:'2026-12-01T10:00:00+00:00',summary:{hybrid:{success_rate:1,invoke_ms:{median:12,p95:12,samples:1}}},trials:[{variant:'hybrid'}]};
  const original=global.fetch;let blob,name;
  global.fetch=vi.fn((path,opts)=>path==='/api/live/benchmark'?(calls.push([path,opts]),Promise.resolve(response({report,report_id:'r1'}))):original(path,opts));
  URL.createObjectURL=vi.fn(b=>{blob=b;return 'blob:test'});URL.revokeObjectURL=vi.fn();
  const click=vi.spyOn(HTMLAnchorElement.prototype,'click').mockImplementation(function(){name=this.download});
  render(<App/>);await screen.findByText('API erreichbar');await nav('Benchmark');
  fireEvent.click(screen.getByRole('button',{name:/Benchmark starten/}));
  fireEvent.click(await screen.findByRole('button',{name:/Bericht als JSON speichern/}));
  expect(click).toHaveBeenCalledTimes(1);expect(name).toBe('benchmark-2026-12-01T10-00-00-00-00.json');
  const text=await new Promise(r=>{const f=new FileReader();f.onload=()=>r(f.result);f.readAsText(blob)});expect(JSON.parse(text)).toEqual(report);
 });
 it('clears the report and explanation as soon as the setup is edited',async()=>{
  render(<App/>);await screen.findByText('API erreichbar');await nav('Benchmark');fireEvent.click(screen.getByRole('button',{name:/Benchmark starten/}));
  fireEvent.click(await screen.findByRole('button',{name:/KI-Erklärung anfordern/}));await screen.findByText('Einordnung der Messung.');
  await nav('Live-Setup');fireEvent.change(screen.getByLabelText('AI-Hub Modell'),{target:{value:'different'}});await nav('Benchmark');
  expect(screen.queryByText('Einordnung der Messung.')).not.toBeInTheDocument();expect(screen.queryByRole('button',{name:/KI-Erklärung anfordern/})).not.toBeInTheDocument();expect(screen.getByText('Noch keine Messdaten')).toBeInTheDocument();
 });
 it('clears the report and explanation when switching environment',async()=>{
  render(<App/>);await screen.findByText('API erreichbar');await nav('Benchmark');fireEvent.click(screen.getByRole('button',{name:/Benchmark starten/}));
  fireEvent.click(await screen.findByRole('button',{name:/KI-Erklärung anfordern/}));await screen.findByText('Einordnung der Messung.');
  await nav('Live-Setup');const select=await screen.findByLabelText('Environment auswählen');await waitFor(()=>expect(select).toBeEnabled());fireEvent.change(select,{target:{value:'test-env'}});fireEvent.click(screen.getByRole('button',{name:'Environment aktivieren'}));
  await waitFor(()=>expect(calls.some(([p])=>p==='/api/live/environments/activate')).toBe(true));await nav('Benchmark');
  expect(screen.queryByText('Einordnung der Messung.')).not.toBeInTheDocument();expect(screen.queryByRole('button',{name:/KI-Erklärung anfordern/})).not.toBeInTheDocument();
 });
 it('demo sends explicit approval and uses same origin',async()=>{
  render(<App/>);await screen.findByText('API erreichbar');await nav('Demo-Labor SIM');fireEvent.click(screen.getByLabelText(/Zustandsänderung ausdrücklich freigeben/));fireEvent.click(screen.getByRole('button',{name:/Demo ausführen/}));await waitFor(()=>expect(calls.some(([p])=>p==='/api/run')).toBe(true));const opts=calls.find(([p])=>p==='/api/run')[1];expect(JSON.parse(opts.body).approve).toBe(true);expect(opts.credentials).toBe('same-origin');
 });
});
