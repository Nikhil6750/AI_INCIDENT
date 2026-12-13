import * as vscode from 'vscode';
import * as path from 'node:path';
import { randomBytes } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdir, writeFile } from 'node:fs/promises';

import { Backend } from './backend';
import { Message, parse, scenarios } from './messages';

const sidebarId = 'incidentCommander.sidebar';
const openCommand = 'incidentCommander.open';
const connectCommand = 'incidentCommander.connect';
type Incident = { id: string; severity: string; status: string };
type Job = { id: string; state: string; incident_ids: string[]; detail: string };

function projectRoot(context: vscode.ExtensionContext): string {
    const configured = vscode.workspace.getConfiguration('incidentCommander').get<string>('projectPath');
    if (configured) return configured;
    const candidates = [path.dirname(context.extensionPath),
        ...((vscode.workspace.workspaceFolders ?? []).map(folder => folder.uri.fsPath))];
    return candidates.find(candidate => existsSync(path.join(candidate, 'backend', 'app', 'main.py')))
        ?? candidates[candidates.length - 1];
}

function html(webview: vscode.Webview, media: vscode.Uri, sidebar: boolean) {
    const nonce = randomBytes(16).toString('hex');
    const asset = (name: string) => webview.asWebviewUri(vscode.Uri.joinPath(media, name));
    const selections = scenarios.map(([id, label]) => `<option value="${id}">${label}</option>`).join('');
    return `<!doctype html>
<html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${webview.cspSource}; script-src 'nonce-${nonce}';">
<link rel="stylesheet" href="${asset('style.css')}"><title>AI Incident Commander</title></head>
<body class="${sidebar ? 'sidebar' : 'dashboard'}">
<header class="masthead"><div><h1>${sidebar ? 'Testbed controls' : 'Incident dashboard'}</h1>
<p id="connection" role="status">Connecting to local backend…</p></div>
<button id="connect" class="secondary" hidden>Reconnect</button></header>
<div id="error" role="alert" hidden></div>
<main>
<section aria-label="Overview" id="overview" class="stats"></section>
<section class="panel" aria-labelledby="control-title"><h2 id="control-title">Simulation control</h2>
<div class="controls"><button id="start">Start testbed</button><button id="stop" class="secondary">Stop testbed</button>
<label class="scenario-label">Scenario<select id="scenario">${selections}</select></label>
<button id="run">Run scenario</button><button id="restore" class="secondary">Restore normal traffic</button></div>
<p id="scenario-status"></p>${sidebar ? '<button id="dashboard">Open investigation dashboard</button>' : ''}</section>
<section class="panel" aria-labelledby="history-title"><h2 id="history-title">Incident history</h2>
<label>Window<select id="incident"><option value="">Latest testbed window</option></select></label>
<p id="incident-status"></p>
<div class="actions"><button id="investigate">Investigate</button><button id="review" class="secondary">Mark reviewed</button><button id="close" class="secondary">Close incident</button><button id="report" class="secondary">Export Markdown</button></div></section>
<section class="panel" aria-labelledby="progress-title"><h2 id="progress-title">Investigation progress</h2>
<p id="job" role="status"></p><ol id="stages" class="stages"></ol><div id="findings"></div></section>
${sidebar ? '' : `
<div class="grid">
<section class="panel" aria-labelledby="graph-title"><h2 id="graph-title">Service dependency graph</h2><div id="graph"></div><p id="service-detail"></p></section>
<section class="panel" aria-labelledby="metrics-title"><h2 id="metrics-title">Request metrics</h2><div id="metrics"></div></section>
</div>
<section class="panel" aria-labelledby="rca-title"><h2 id="rca-title">Root-cause report</h2><div id="root-cause"></div></section>
<section class="panel" aria-labelledby="telemetry-title"><h2 id="telemetry-title">Anomalies and telemetry</h2><div id="telemetry"></div></section>
<section class="panel" aria-labelledby="evidence-title"><h2 id="evidence-title">Evidence inspector</h2><div id="evidence">Select an evidence reference.</div></section>
<section class="panel" aria-labelledby="chat-title"><h2 id="chat-title">Ask Incident Commander</h2>
<form id="chat"><label for="question">Question about the selected incident</label><div class="actions">
<input id="question" maxlength="500" placeholder="How did the failure propagate?" required>
<button id="ask">Ask</button></div></form><div id="answer" role="status"></div></section>`}
</main><script nonce="${nonce}" src="${asset('main.js')}"></script></body></html>`;
}

export function activate(context: vscode.ExtensionContext) {
    const configuration = vscode.workspace.getConfiguration('incidentCommander');
    const backend = new Backend({ root: projectRoot(context),
        port: configuration.get('backendPort', 8765), basePort: configuration.get('testbedBasePort', 8810) });
    const media = vscode.Uri.joinPath(context.extensionUri, 'media');
    const views = new Set<vscode.Webview>();
    let panel: vscode.WebviewPanel | undefined;
    let selected: string | null = null;
    let followedJob: string | undefined;
    let previousJob: string | undefined;
    let refreshInProgress = false;
    let refreshAgain = false;
    let revision = 0;

    async function broadcast(value: unknown) {
        await Promise.allSettled([...views].map(view => view.postMessage(value)));
    }

    async function refresh() {
        if (refreshInProgress) {
            refreshAgain = true;
            return;
        }
        refreshInProgress = true;
        const currentRevision = revision;
        try {
            const health = await backend.health();
            const [testbed, incidents, job] = await Promise.all([
                backend.request<unknown>('/testbed'),
                backend.request<Incident[]>('/incidents'),
                backend.request<Job | null>('/jobs/latest'),
            ]);
            if (currentRevision !== revision) return;
            if (job?.state === 'completed' && job.id !== previousJob) {
                if (job.id === followedJob || selected === null) {
                    selected = job.incident_ids[0] ?? null;
                }
                previousJob = job.id;
            }
            if (selected && !incidents.some(incident => incident.id === selected)) selected = null;
            const selection = selected;
            const suffix = selection ? `?incident_id=${selection}` : '';
            const [graph, telemetry, changes] = await Promise.all([
                backend.request<unknown>(`/graph${suffix}`),
                backend.request<unknown>(`/telemetry${suffix}`, { optional: true }),
                selection ? Promise.resolve([]) : backend.request<unknown>('/telemetry/changes'),
            ]);
            if (currentRevision === revision) {
                await broadcast({ type: 'state', health, testbed, incidents, job, selected: selection, graph, telemetry, changes });
            }
        } catch (error) {
            await broadcast({ type: 'disconnected', message: String((error as Error).message) });
        } finally {
            refreshInProgress = false;
            if (refreshAgain) {
                refreshAgain = false;
                void refresh();
            }
        }
    }

    async function connect() {
        await backend.ensure();
        await refresh();
    }

    async function handle(message: Message, view: vscode.Webview) {
        const post = (value: unknown) => view.postMessage(value);
        switch (message.type) {
            case 'ready': case 'connect':
                await connect();
                return;
            case 'refresh':
                await refresh();
                return;
            case 'dashboard':
                await vscode.commands.executeCommand(openCommand);
                return;
            case 'select':
                selected = message.id;
                revision += 1;
                await refresh();
                return;
            case 'evidence':
                await post({ type: 'evidence', record: await backend.request(`/evidence/${message.id}`) });
                return;
            case 'report': {
                const report = await backend.request<string>(`/incidents/${message.id}/report`);
                const directory = path.join(backend.dataDir, 'reports');
                await mkdir(directory, { recursive: true });
                const file = path.join(directory, `incident-${message.id}.md`);
                await writeFile(file, report, 'utf8');
                await vscode.window.showTextDocument(vscode.Uri.file(file), { preview: false });
                void vscode.window.showInformationMessage(`Report saved to ${file}`);
                return;
            }
            case 'ask':
                await post({ type: 'answer', ...await backend.request<object>(`/incidents/${message.id}/ask`, {
                    method: 'POST', body: { question: message.question }, timeout: 13000,
                }) });
                return;
            case 'review':
                await backend.request(`/incidents/${message.id}`, { method: 'PATCH', body: { status: message.status } });
                await refresh();
                return;
            default: {
                const route = message.type === 'investigate' ? `/incidents/${message.id}/investigate`
                    : `/testbed/${message.type === 'scenario' ? 'scenarios' : message.type}`;
                const job = await backend.request<Job>(route, {
                    method: 'POST', body: message.type === 'scenario' ? { scenario: message.scenario } : undefined,
                });
                followedJob = job.id;
                await refresh();
            }
        }
    }

    function attach(webview: vscode.Webview, sidebar: boolean) {
        views.add(webview);
        webview.options = { enableScripts: true, localResourceRoots: [media] };
        const listener = webview.onDidReceiveMessage(raw => {
            const message = parse(raw);
            if (message) {
                void handle(message, webview).catch(error => webview.postMessage({
                    type: message.type === 'connect' || message.type === 'ready' ? 'disconnected' : 'error',
                    message: (error as Error).message,
                }));
            }
        });
        webview.html = html(webview, media, sidebar);
        return () => { listener.dispose(); views.delete(webview); };
    }

    context.subscriptions.push(
        { dispose: () => backend.dispose() },
        vscode.window.registerWebviewViewProvider(sidebarId, {
            resolveWebviewView(view) {
                const dispose = attach(view.webview, true);
                view.onDidDispose(dispose);
            },
        }),
        vscode.commands.registerCommand(openCommand, () => {
            if (panel) {
                panel.reveal();
                return;
            }
            panel = vscode.window.createWebviewPanel('incidentCommander.dashboard', 'AI Incident Commander',
                vscode.ViewColumn.One, { retainContextWhenHidden: true });
            const dispose = attach(panel.webview, false);
            panel.onDidDispose(() => { dispose(); panel = undefined; });
        }),
        vscode.commands.registerCommand(connectCommand, connect),
    );
    return { connect, health: () => backend.health() };
}
