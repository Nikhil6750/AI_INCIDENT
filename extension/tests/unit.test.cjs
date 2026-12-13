const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { test } = require('node:test');
const vm = require('node:vm');
const { parseHTML } = require('linkedom');
const { parse } = require('../dist/messages.js');
const { Backend } = require('../dist/backend.js');

const id = 'a'.repeat(32);

test('webview messages validate routes, scenario IDs and question bounds', () => {
    assert.deepEqual(parse({ type: 'scenario', scenario: 'payment-database' }),
        { type: 'scenario', scenario: 'payment-database' });
    assert.deepEqual(parse({ type: 'ask', id, question: '  What happened? ' }),
        { type: 'ask', id, question: 'What happened?' });
    assert.equal(parse({ type: 'scenario', scenario: '../reject' }), undefined);
    assert.equal(parse({ type: 'evidence', id: '?id=1' }), undefined);
    assert.equal(parse({ type: 'ask', id, question: 'x'.repeat(501) }), undefined);
    assert.equal(parse({ type: 'runCommand', command: 'unknown' }), undefined);
});

test('a failed backend connection gives a usable loopback error', async () => {
    const backend = new Backend({ root: '.', port: 0, basePort: 8810 });
    await assert.rejects(backend.health(), /Cannot reach AI Incident Commander/);
});

test('webview renders real-shaped incident data, evidence and errors as text', () => {
    const ids = ['connection', 'error', 'overview', 'scenario-status', 'incident-status', 'job',
        'stages', 'findings', 'graph', 'service-detail', 'metrics', 'root-cause', 'telemetry', 'evidence', 'answer'];
    const controls = ['start', 'stop', 'restore', 'connect', 'dashboard', 'run', 'investigate', 'review', 'close', 'report', 'ask'];
    const { window, document } = parseHTML(`
        <html><body>${ids.map(name => `<div id="${name}"></div>`).join('')}
        ${controls.map(name => `<button id="${name}"></button>`).join('')}
        <select id="scenario"><option value="payment-database" selected>Database failure</option></select>
        <select id="incident"></select><input id="question"><form id="chat"></form></body></html>`);
    const sent = [];
    const sandbox = {
        document, window: { addEventListener: window.addEventListener.bind(window), setInterval: () => undefined },
        acquireVsCodeApi: () => ({ postMessage: message => sent.push(JSON.parse(JSON.stringify(message))) }),
    };
    // linkedom treats select.value as getter-only. Chromium supports assigning it.
    Object.defineProperty(document.getElementById('incident'), 'value', { writable: true, value: '' });
    const source = readFileSync(require.resolve('../media/main.js'), 'utf8');
    vm.runInNewContext(source, sandbox);
    function receive(data) {
        const event = new window.Event('message');
        event.data = data;
        window.dispatchEvent(event);
    }
    const report = { mode: 'offline', summary: 'Checkout failed', explanation: 'Database connection failed',
        impact: 'Six checkout traces', evidence: [], uncertainties: [], next_checks: ['Inspect database'] };
    receive({ type: 'state', selected: id, health: { reasoning: 'offline' },
        testbed: { running: true, states: [], scenario: 'payment-database', baseline_windows: 8 },
        incidents: [{ id, status: 'findings ready', severity: 'critical', services: ['database'],
            detected_at: '2026-12-13T00:00:00Z', stages: [{ stage: 'Evidence Verification', state: 'completed', detail: '' }],
            candidates: [], findings: [], anomalies: [], report }],
        job: { id, state: 'completed', detail: '1 incident', stages: [] }, graph: { nodes: [], edges: [] }, telemetry: null });
    assert.match(document.getElementById('root-cause').textContent, /Offline reasoning.*Database connection failed/);
    assert.match(document.getElementById('stages').textContent, /Evidence Verification/);
    document.getElementById('restore').click();
    assert.deepEqual(sent.map(message => message.type), ['ready', 'restore']);
    receive({ type: 'evidence', record: { message: '<img src=x onerror=alert(1)>' } });
    assert.match(document.getElementById('evidence').textContent, /<img src=x onerror=alert\(1\)>/);
    assert.equal(document.querySelector('img'), null);
    document.getElementById('answer').scrollIntoView = () => undefined;
    receive({ type: 'answer', mode: 'offline', answer: 'Payment call failed', evidence_ids: [id] });
    assert.match(document.getElementById('answer').textContent, /Offline answer.*Payment call failed/);
    receive({ type: 'disconnected', message: 'Port unavailable' });
    assert.equal(document.getElementById('start').disabled, true);
    assert.match(document.getElementById('error').textContent, /Port unavailable/);
});
