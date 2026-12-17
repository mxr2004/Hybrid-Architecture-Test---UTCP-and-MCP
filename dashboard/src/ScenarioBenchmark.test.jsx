import React from 'react';
import {describe, it, expect, vi, afterEach} from 'vitest';
import {render, screen, fireEvent, cleanup} from '@testing-library/react';
import {ScenarioBenchmark} from './ScenarioBenchmark';

afterEach(cleanup);
const stat = (m) => ({median: m, p95: m, samples: 3});
const report = {
  timestamp_utc: '2026-12-01T10:00:00+00:00',
  method: {scenarios: {read_chain: '9-stufiger Lese-Ablauf (9 Tools)'}, hypotheses_written_before_run: ['H1: vorab festgelegt']},
  summary: {read_chain: {
    mcp: {runs: 3, runs_ok: 3, paths: {mcp: 27}, errors: {}, total_ms: stat(7000), discovery_ms: stat(600), invoke_ms_sum: stat(6400)},
    hybrid: {runs: 3, runs_ok: 2, paths: {utcp: 18}, errors: {timeout: 1}, total_ms: stat(4000), discovery_ms: stat(500), invoke_ms_sum: stat(3500)}}},
  created_issues: [12]};
const base = {busy: false, disabled: false, onRun: () => {}, onExport: () => {}, report: null, error: ''};

describe('ScenarioBenchmark', () => {
  it('sends read-only settings by default and never allows writes implicitly', () => {
    const onRun = vi.fn();
    render(<ScenarioBenchmark {...base} onRun={onRun}/>);
    expect(screen.queryByText(/Echte Änderungen/)).toBeNull();
    fireEvent.click(screen.getByRole('button', {name: /Szenarien ausführen/}));
    expect(onRun).toHaveBeenCalledWith({repetitions: 3, write_repetitions: 0, allow_writes: false});
  });

  it('requires the explicit checkbox for writes and shows the warning', () => {
    const onRun = vi.fn();
    render(<ScenarioBenchmark {...base} onRun={onRun}/>);
    fireEvent.click(screen.getByRole('checkbox', {name: /Schreibzugriffe/}));
    expect(screen.getByText(/Echte Änderungen/)).toBeInTheDocument();
    expect(screen.getByText(/kein automatisches Aufräumen/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: /Szenarien ausführen/}));
    expect(onRun).toHaveBeenCalledWith({repetitions: 3, write_repetitions: 2, allow_writes: true});
  });

  it('blocks out-of-range values', () => {
    render(<ScenarioBenchmark {...base}/>);
    fireEvent.change(screen.getByLabelText(/Wiederholungen/), {target: {value: '11'}});
    expect(screen.getByRole('button', {name: /Szenarien ausführen/})).toBeDisabled();
  });

  it('shows raw results with failures, simulated-outage caveat, created issues and hypotheses', () => {
    const onExport = vi.fn();
    render(<ScenarioBenchmark {...base} onExport={onExport} report={report}/>);
    expect(screen.getByText('9-stufiger Lese-Ablauf (9 Tools)')).toBeInTheDocument();
    expect(screen.getByText('3/3')).toBeInTheDocument();
    expect(screen.getByText('2/3')).toBeInTheDocument();  // failures stay visible
    expect(screen.getByText('timeout 1')).toBeInTheDocument();
    expect(screen.getByText(/Pfadausfälle sind simuliert/)).toBeInTheDocument();
    expect(screen.getByText(/#12/)).toBeInTheDocument();
    expect(screen.getByText('H1: vorab festgelegt')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: /Szenario-Bericht als JSON speichern/}));
    expect(onExport).toHaveBeenCalledTimes(1);
  });

  it('disables running while another live action is busy or setup is dirty', () => {
    const {rerender} = render(<ScenarioBenchmark {...base} busy={true}/>);
    expect(screen.getByRole('button', {name: /Szenarien laufen/})).toBeDisabled();
    rerender(<ScenarioBenchmark {...base} disabled={true} error="Fehlertext"/>);
    expect(screen.getByRole('button', {name: /Szenarien ausführen/})).toBeDisabled();
    expect(screen.getByRole('alert').textContent).toBe('Fehlertext');
  });
});
