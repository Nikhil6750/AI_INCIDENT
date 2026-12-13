const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { createServer } = require('node:http');
const { test } = require('node:test');
const vm = require('node:vm');
const { parseHTML } = require('linkedom');
const { parse } = require('../dist/messages.js');
const { Backend } = require('../dist/backend.js');
const { locateProject, projectPath } = require('../dist/project.js');

const id = 'a'.repeat(32);

test('webview messages validate routes, scenario IDs and question bounds', () => {
    assert.deepEqual(parse({ type: 'scenario', scenario: 'payment-database' }),
        { type: 'scenario', scenario: 'payment-database' });
    assert.deepEqual(parse({ type: 'ask', id, question: '  What happened? ' }),
        { type: 'ask', id, question: 'What happened?' });
    assert.deepEqual(parse({ type: 'setProvider', reasoningMode: 'gemini', geminiModel: ' gemini-3.8-flash ' }),
        { type: 'setProvider', reasoningMode: 'gemini', geminiModel: 'gemini-3.8-flash' });
    assert.deepEqual(parse({ type: 'testProvider' }), { type: 'testProvider' });
    assert.deepEqual(parse({ type: 'configureGeminiKey' }), { type: 'configureGeminiKey' });
    assert.equal(parse({ type: 'setProvider', reasoningMode: 'unknown', geminiModel: 'gemini-3.8-flash' }), undefined);
    assert.equal(parse({ type: 'setProvider', reasoningMode: 'gemini', geminiModel: '../bad' }), undefined);
    assert.equal(parse({ type: 'scenario', scenario: '../reject' }), undefined);
    assert.equal(parse({ type: 'evidence', id: '?id=1' }), undefined);
    assert.equal(parse({ type: 'ask', id, question: 'x'.repeat(501) }), undefined);
    assert.equal(parse({ type: 'runCommand', command: 'unknown' }), undefined);
});

test('a failed backend connection gives a usable loopback error', async () => {
    const backend = new Backend({ root: '.', port: 0, basePort: 8810 });
    await assert.rejects(backend.health(), /Cannot reach AI Incident Commander/);
});

test('validates remembered roots and refuses relative or unrelated project paths', () => {
    const repo = path.resolve(__dirname, '..', '..');
    assert.equal(projectPath('.'), undefined);
    assert.equal(projectPath(path.join(repo, 'extension')), undefined);
    assert.equal(locateProject([undefined, path.join(repo, 'extension'), repo]), projectPath(repo));
});

test('does not start against a conflicting loopback service or a different checkout', async t => {
    let response;
    const server = createServer((_request, reply) => {
        reply.setHeader('Content-Type', 'application/json');
        reply.end(JSON.stringify(response));
    });
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    t.after(() => server.close());
    const backend = new Backend({ root: '.', port: server.address().port, basePort: 8810 });
    response = { service: 'App using the configured port' };
    await assert.rejects(backend.ensure(), /in use by another application/);
    response = { service: 'AI Incident Commander', state_key: 'another-checkout' };
    await assert.rejects(backend.ensure(), /serving another checkout/);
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
        job: { id, state: 'completed', detail: '1 incident', stages: [] },
        graph: { nodes: [{service: 'payment', state: 'critical'}, {service: 'database', state: 'critical'}],
            edges: [{source: 'payment', target: 'database', calls: 6, failures: 6, evidence_ids: [id]}],
            suspected_service: 'database', affected_services: ['payment', 'database'] }, telemetry: null });
    assert.match(document.getElementById('root-cause').textContent, /Offline reasoning.*Database connection failed/);
    assert.match(document.getElementById('stages').textContent, /Evidence Verification/);
    assert.equal(document.querySelector('.graph-node.suspected').getAttribute('aria-label'), 'database · suspected cause');
    assert.equal(document.querySelector('.graph-node.affected').getAttribute('aria-label'), 'payment · affected');
    document.querySelector('.edge-control').dispatchEvent(new window.Event('click'));
    assert.match(document.getElementById('service-detail').textContent, /payment → database.*6 failed/);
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

test('webview renders Gemini, fallback and provider status states safely without secrets', () => {
    const ids = ['connection', 'error', 'overview', 'scenario-status', 'incident-status', 'job',
        'stages', 'findings', 'graph', 'service-detail', 'metrics', 'root-cause', 'telemetry',
        'evidence', 'answer', 'provider-pill', 'provider-status'];
    const controls = ['start', 'stop', 'restore', 'connect', 'dashboard', 'run', 'investigate',
        'review', 'close', 'report', 'ask', 'save-provider', 'configure-key', 'clear-key', 'test-provider'];
    const { window, document } = parseHTML(`
        <html><body>${ids.map(name => `<div id="${name}"></div>`).join('')}
        ${controls.map(name => `<button id="${name}"></button>`).join('')}
        <select id="scenario"><option value="payment-database" selected>Database failure</option></select>
        <select id="provider-mode"><option value="offline">Offline</option><option value="gemini">Gemini</option></select>
        <input id="gemini-model"><datalist id="gemini-models"></datalist>
        <select id="incident"></select><input id="question"><form id="chat"></form></body></html>`);
    const sent = [];
    const sandbox = {
        document, window: { addEventListener: window.addEventListener.bind(window), setInterval: () => undefined },
        acquireVsCodeApi: () => ({ postMessage: message => sent.push(JSON.parse(JSON.stringify(message))) }),
    };
    Object.defineProperty(document.getElementById('incident'), 'value', { writable: true, value: '' });
    const source = readFileSync(require.resolve('../media/main.js'), 'utf8');
    vm.runInNewContext(source, sandbox);
    function receive(data) {
        const event = new window.Event('message');
        event.data = data;
        window.dispatchEvent(event);
    }
    receive({
        type: 'state', selected: id,
        health: {
            reasoning: 'gemini configured',
            provider_status: {
                provider: 'gemini', state: 'configured', model: 'gemini-3.8-flash',
                key_configured: true, detail: 'Gemini configured (gemini-3.8-flash). Run Test Connection to verify.',
            },
        },
        providerConfig: { reasoningMode: 'gemini', geminiModel: 'gemini-3.8-flash' },
        testbed: { running: true, states: [], scenario: 'payment-database', baseline_windows: 8 },
        incidents: [{
            id, status: 'findings ready', severity: 'critical', services: ['database'],
            detected_at: '2026-12-13T00:00:00Z', stages: [], candidates: [], findings: [], anomalies: [],
            report: {
                mode: 'offline', fallback_from: 'gemini', fallback_reason: 'Rate limit reached.',
                summary: 'Checkout failed', explanation: 'Database connection failed',
                impact: 'Six traces', evidence: [], uncertainties: [], next_checks: [],
            },
        }],
        job: { id, state: 'completed', detail: '1 incident', stages: [] },
        graph: { nodes: [], edges: [], affected_services: [] }, telemetry: null,
    });
    assert.match(document.getElementById('provider-pill').textContent, /Gemini configured \(unverified\)/);
    assert.match(document.getElementById('root-cause').textContent, /Offline fallback \(gemini unavailable\)/);
    document.getElementById('answer').scrollIntoView = () => undefined;
    receive({ type: 'answer', mode: 'gemini', model: 'gemini-3.8-flash', answer: 'Database failed.', evidence_ids: [id] });
    assert.match(document.getElementById('answer').textContent, /Gemini answer · gemini-3\.8-flash/);
    document.getElementById('test-provider').click();
    assert.equal(sent.at(-1).type, 'testProvider');
});
