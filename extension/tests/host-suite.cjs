const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const net = require('node:net');
const path = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const vscode = require('vscode');

async function ports() {
    for (let base = 23700; base < 23900; base += 6) {
        const servers = [];
        try {
            for (let port = base; port < base + 6; port += 1) {
                const server = net.createServer();
                await new Promise((resolve, reject) => server.once('error', reject).listen(port, '127.0.0.1', resolve));
                servers.push(server);
            }
            return { backend: base, testbed: base + 1 };
        } catch (error) {
            if (error.code !== 'EADDRINUSE' && error.code !== 'EACCES') throw error;
        } finally {
            await Promise.all(servers.map(server => new Promise(resolve => server.close(resolve))));
        }
    }
    throw new Error('No isolated ports available for the test host.');
}

async function run() {
    const extension = vscode.extensions.getExtension('nikhil6750.ai-incident-commander');
    assert.ok(extension, 'development extension discovered');
    const assigned = await ports();
    const configuration = vscode.workspace.getConfiguration('incidentCommander');
    await configuration.update('backendPort', assigned.backend, vscode.ConfigurationTarget.Global);
    await configuration.update('testbedBasePort', assigned.testbed, vscode.ConfigurationTarget.Global);
    const api = await extension.activate();
    assert.ok(api.testing, 'extension is running in test mode');
    const { testing } = api;
    const commands = await vscode.commands.getCommands(true);
    assert.ok(['open', 'connect', 'locate', 'configureGeminiKey', 'clearGeminiKey', 'testProvider']
        .every(command => commands.includes(`incidentCommander.${command}`)));

    let state;
    let fault;
    let answer;
    let evidence;
    const receive = event => {
        if (event.type === 'state') state = event;
        if (event.type === 'error' || event.type === 'disconnected') fault = event.message;
        if (event.type === 'answer') answer = event;
        if (event.type === 'evidence') evidence = event.record;
    };
    const unobserve = testing.observe(receive);
    const dispatch = (type, data = {}, picker) => testing.dispatch({ type, ...data }, receive, picker);
    async function until(label, matches) {
        const deadline = Date.now() + 90000;
        while (Date.now() < deadline) {
            assert.equal(fault, undefined, label);
            if (matches(state)) return state;
            await dispatch('refresh');
            if (state?.job?.state === 'failed') assert.fail(`${label}. ${state.job.detail}`);
            await delay(100);
        }
        const activeStage = state?.job?.stages.find(step => step.state === 'running');
        assert.fail(`Timed out waiting for ${label}. Last job ${state?.job?.state ?? 'absent'}, ${activeStage?.detail || state?.job?.detail || 'no detail'}.`);
    }
    async function job(type, data) {
        const before = state?.job?.id;
        await dispatch(type, data);
        return until(type, next => next?.job?.id !== before && next?.job?.state === 'completed');
    }

    try {
        await dispatch('ready');
        assert.equal(fault, undefined);
        assert.equal((await api.health()).service, 'AI Incident Commander');
        await dispatch('locate', {}, async () => [vscode.Uri.file(path.dirname(extension.extensionPath))]);
        assert.equal(fault, undefined);
        const configuredRoot = vscode.workspace.getConfiguration('incidentCommander').get('projectPath');
        assert.ok(configuredRoot);
        assert.equal(path.relative(configuredRoot, await fs.realpath(path.dirname(extension.extensionPath))), '');
        await dispatch('dashboard');
        await vscode.commands.executeCommand('workbench.view.extension.incidentCommander');
        await vscode.commands.executeCommand('incidentCommander.sidebar.focus');
        assert.ok(extension.isActive);

        const normal = await job('start');
        assert.equal(normal.testbed.states.length, 5);
        assert.ok(normal.testbed.states.every(service => service.state === 'healthy'));
        assert.equal(normal.testbed.baseline_windows, 8);
        assert.equal(normal.job.incident_ids.length, 0);
        await dispatch('connect');
        assert.ok(state.testbed.running);
        assert.equal(state.job.id, normal.job.id);
        console.log('PASS: command and view registration, automatic startup, location, reconnect and healthy testbed');

        const failed = await job('scenario', { scenario: 'payment-database' });
        const id = failed.job.incident_ids[0];
        assert.ok(id);
        assert.equal(failed.selected, id);
        assert.equal(failed.graph.suspected_service, 'database');
        assert.ok(failed.graph.edges.some(edge => edge.source === 'payment' && edge.target === 'database' && edge.failures));
        assert.ok(failed.telemetry.records.some(record => record.kind === 'log' && record.code === 'database.open_failed'));
        assert.ok(failed.incidents.find(incident => incident.id === id).candidates[0].verification
            .every(result => result.status === 'verified'));
        await job('investigate', { id });
        await dispatch('ask', { id, question: 'Why did Payment Service fail?' });
        assert.equal(answer.mode, 'offline');
        assert.match(answer.answer, /payment's request to database failed/);
        await dispatch('evidence', { id: answer.evidence_ids[0] });
        assert.equal(evidence.service, 'payment');
        assert.equal(evidence.peer, 'database');
        await dispatch('report', { id });
        const report = await fs.readFile(path.join(await testing.dataDir(), 'reports', `incident-${id}.md`), 'utf8');
        assert.match(report, /SQLite dependency could not open its database/);
        assert.match(report, /Verified observations/);
        await dispatch('review', { id, status: 'reviewed' });
        await until('reviewed incident', next => next?.incidents.some(item => item.id === id && item.status === 'reviewed'));
        await dispatch('review', { id, status: 'closed' });
        await until('closed incident', next => next?.incidents.some(item => item.id === id && item.status === 'closed'));
        console.log('PASS: scenario, live telemetry, graph, rerun, evidence, offline chat, export, review and close');

        const recovered = await job('restore');
        assert.equal(recovered.selected, null);
        assert.ok(recovered.testbed.states.every(service => service.state === 'healthy'));
        await dispatch('select', { id });
        await until('historical incident selection', next => next?.selected === id);
        await dispatch('ask', { id, question: 'Has the system recovered?' });
        assert.match(answer.answer, /Recovery observed.*6 checkout requests succeeded/);
        assert.ok(answer.evidence_ids.length >= 6);
        await dispatch('select', { id: null });
        const stopped = await job('stop');
        assert.equal(stopped.testbed.running, false);
        assert.equal(stopped.graph.edges.length, 0);
        assert.equal(stopped.telemetry, null);
        assert.equal(fault, undefined);
        console.log('PASS: restore, cited recovery, saved history and stop');
    } finally {
        unobserve();
        testing.shutdown();
    }
}

module.exports = { run };
