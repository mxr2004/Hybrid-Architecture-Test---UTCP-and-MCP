import React from 'react';
import {describe, it, expect, vi, afterEach} from 'vitest';
import {render, screen, waitFor, cleanup} from '@testing-library/react';
import {ActivityFeed} from './ActivityFeed';

afterEach(cleanup);
const entry = o => ({seq: 1, kind: 'invoke', tool_id: 'github_get_repo', path: 'mcp', variant: 'hybrid',
  state: 'ok', error: null, started_at: '2026-12-01T10:00:00+00:00', duration_ms: 12.34, ...o});

describe('ActivityFeed', () => {
  it('shows protocol, running state and finished duration', async () => {
    const data = {source: 'agent', entries: [
      entry({seq: 1, kind: 'discovery', tool_id: null, path: 'utcp', duration_ms: 5}),
      entry({seq: 2, path: 'utcp', state: 'running', duration_ms: null, elapsed_ms: 40}),
      entry({seq: 3, path: 'mcp', state: 'ok', duration_ms: 12.34}),
      entry({seq: 4, path: null, state: 'error', error: 'invalid_parameters', duration_ms: 0.2})]};
    render(<ActivityFeed source="agent" active={true} fetchActivity={async () => data}/>);
    const rows = await screen.findAllByRole('listitem');
    expect(rows).toHaveLength(4);
    const byState = s => rows.find(r => r.dataset.state === s);
    expect(byState('running').textContent).toMatch(/UTCP/);
    expect(byState('running').textContent).toMatch(/läuft/);
    expect(byState('ok').textContent).toMatch(/MCP/);
    expect(byState('ok').textContent).toMatch(/fertig · 12,3 ms/);
    expect(byState('error').textContent).toMatch(/kein Pfad/);
    expect(byState('error').textContent).toMatch(/ungültige Parameter/);
    expect(screen.getByRole('status').textContent).toMatch(/Aufruf läuft/);
  });

  it('ignores entries from another source and polls only while active', async () => {
    const fetchActivity = vi.fn(async () => ({source: 'benchmark', entries: [entry({})]}));
    const {rerender} = render(<ActivityFeed source="agent" active={false} fetchActivity={fetchActivity} intervalMs={20}/>);
    await waitFor(() => expect(fetchActivity).toHaveBeenCalledTimes(1));
    expect(screen.queryAllByRole('listitem')).toHaveLength(0);
    rerender(<ActivityFeed source="agent" active={true} fetchActivity={fetchActivity} intervalMs={20}/>);
    await waitFor(() => expect(fetchActivity.mock.calls.length).toBeGreaterThanOrEqual(3));
    rerender(<ActivityFeed source="agent" active={false} fetchActivity={fetchActivity} intervalMs={20}/>);
    await new Promise(r => setTimeout(r, 30));
    const settled = fetchActivity.mock.calls.length;
    await new Promise(r => setTimeout(r, 80));
    expect(fetchActivity.mock.calls.length).toBe(settled);
  });

  it('reports an unreachable feed without hiding earlier entries', async () => {
    let fail = false;
    const fetchActivity = vi.fn(async () => { if (fail) throw new Error('x'); return {source: 'agent', entries: [entry({})]}; });
    const {rerender} = render(<ActivityFeed source="agent" active={true} fetchActivity={fetchActivity} intervalMs={20}/>);
    await screen.findByRole('listitem');
    fail = true;
    await screen.findByText(/nicht erreichbar/);
    expect(screen.getAllByRole('listitem')).toHaveLength(1);
    rerender(<ActivityFeed source="agent" active={false} fetchActivity={fetchActivity}/>);
  });
});
