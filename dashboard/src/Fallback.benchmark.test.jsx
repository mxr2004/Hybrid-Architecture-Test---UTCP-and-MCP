import {beforeEach, afterEach, expect, test, vi} from 'vitest';
import {fireEvent, waitFor} from '@testing-library/react';
import {readFileSync} from 'node:fs';

let calls;
beforeEach(() => {
  calls = [];
  const html = readFileSync('../admin_ui.html', 'utf8');
  document.documentElement.innerHTML = html.match(/<html[^>]*>([\s\S]*)<\/html>/i)[1];
  globalThis.fetch = vi.fn(async (path, options = {}) => {
    calls.push([path, options]);
    let data = {};
    if (path === '/api/live/benchmark') data = {report: {summary: {}}, report_id: 'report-1'};
    if (path === '/api/live/benchmark/explain') data = {explanation: '<b>Nur Text</b>'};
    if (path === '/api/live/status') data = {settings: {}};
    return {ok: true, json: async () => data};
  });
  const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
  window.eval(script);
});
afterEach(() => { vi.restoreAllMocks(); document.documentElement.innerHTML = ''; });

test('Fallback fordert Erklärung nur nach Benchmark an und verwirft sie bei Setupänderung', async () => {
  const explain = document.getElementById('benchmark-explain');
  expect(explain.disabled).toBe(true);
  fireEvent.click(document.getElementById('benchmark'));
  await waitFor(() => expect(explain.disabled).toBe(false));
  fireEvent.click(explain);
  await waitFor(() => expect(document.getElementById('benchmark-explanation').textContent).toBe('<b>Nur Text</b>'));
  expect(document.getElementById('benchmark-explanation').querySelector('b')).toBeNull();
  const request = calls.find(([path]) => path === '/api/live/benchmark/explain');
  expect(JSON.parse(request[1].body)).toEqual({report_id: 'report-1'});
  fireEvent.input(document.getElementById('setup-repository'));
  expect(explain.disabled).toBe(true);
  expect(document.getElementById('benchmark-explanation').textContent).toContain('Noch keine');
});
