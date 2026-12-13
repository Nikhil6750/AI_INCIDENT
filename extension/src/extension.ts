import * as vscode from 'vscode';
import * as path from 'node:path';
import { randomBytes } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';

import { Backend, BackendUnavailable, ProviderConfig } from './backend';
import { Message, parse, ReasoningProvider, scenarios } from './messages';
import { locateProject, projectPath } from './project';

const sidebarId = 'incidentCommander.sidebar';
const openCommand = 'incidentCommander.open';
const connectCommand = 'incidentCommander.connect';
const locateCommand = 'incidentCommander.locate';
const configureKeyCommand = 'incidentCommander.configureGeminiKey';
const clearKeyCommand = 'incidentCommander.clearGeminiKey';
const testProviderCommand = 'incidentCommander.testProvider';
const geminiSecretKey = 'incidentCommander.geminiApiKey';

type Incident = { id: string; severity: string; status: string };
type Job = { id: string; state: string; incident_ids: string[]; detail: string };
type Post = (value: unknown) => void | Thenable<boolean>;
type ChooseFolder = () => Thenable<readonly vscode.Uri[] | undefined>;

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
<header class="masthead"><div><h1>${sidebar ? 'Incident Commander' : 'Investigation'}</h1>
<p id="connection" role="status">Connecting to local backend…</p></div>
<div class="actions"><button id="locate" class="secondary" hidden>Locate project</button>
<button id="connect" class="secondary" hidden>Reconnect</button></div></header>
<div id="error" role="alert" hidden></div>
<main>
<section aria-label="Overview" id="overview" class="stats"></section>
<section class="panel controls-panel" aria-labelledby="control-title"><h2 id="control-title">Testbed</h2>
<div class="controls"><button id="start">Start testbed</button>
<label class="scenario-label">Scenario<select id="scenario">${selections}</select></label>
<button id="run">Run scenario</button><button id="restore" class="secondary">Restore normal traffic</button><button id="stop" class="secondary">Stop</button></div>
<p id="scenario-status"></p>${sidebar ? '<button id="dashboard">Open investigation dashboard</button>' : ''}</section>
${sidebar ? '' : `
<section class="panel provider-panel" aria-labelledby="provider-title">
<div class="panel-head"><h2 id="provider-title">AI reasoning provider</h2><span id="provider-pill" class="pill">Offline reasoning</span></div>
<div class="controls">
<label>Reasoning mode<select id="provider-mode"><option value="offline">Offline</option><option value="gemini">Google Gemini</option><option value="openai">OpenAI</option></select></label>
<label>Gemini model<input id="gemini-model" list="gemini-models" placeholder="gemini-3.5-flash-lite" maxlength="80"></label>
<datalist id="gemini-models"></datalist>
<button id="save-provider" type="button" class="secondary">Apply</button>
<button id="configure-key" type="button" class="secondary">Configure Gemini key</button>
<button id="clear-key" type="button" class="secondary">Clear key</button>
<button id="test-provider" type="button">Test connection</button>
</div>
<p id="provider-status" role="status"></p></section>`}
<section class="panel selection" aria-labelledby="history-title"><h2 id="history-title">Incidents</h2>
<div class="actions"><label>Evidence window<select id="incident"><option value="">Live testbed</option></select></label>
<button id="investigate" class="secondary">Run investigation</button><button id="report" class="secondary">Export Markdown</button></div>
<p id="incident-status"></p>
<details class="diagnostics"><summary>Incident actions</summary><div class="actions"><button id="review" class="secondary">Mark reviewed</button>
<button id="close" class="secondary">Close incident</button></div></details></section>
<div class="operation"><p id="job" role="status"></p><details class="diagnostics"><summary>Investigation stages</summary>
<ol id="stages" class="stages"></ol><div id="findings"></div></details></div>
${sidebar ? '' : `
<section class="panel topology" aria-labelledby="graph-title"><h2 id="graph-title">Service dependencies</h2><div id="graph"></div><div id="service-detail" aria-live="polite"></div></section>
<section class="panel" aria-labelledby="rca-title"><h2 id="rca-title">Root-cause investigation</h2><div id="root-cause"></div></section>
<section class="panel" aria-labelledby="chat-title"><h2 id="chat-title">Ask Incident Commander</h2>
<div id="answer" role="log" aria-live="polite"></div>
<form id="chat"><label for="question">Question about the selected incident</label><div class="actions">
<input id="question" maxlength="500" placeholder="Why did Payment Service fail?" required>
<button id="ask">Ask</button></div></form></section>
<details class="panel diagnostics"><summary>Request metrics and telemetry</summary><div id="metrics"></div><div id="telemetry"></div></details>
<section id="evidence-panel" class="panel" aria-labelledby="evidence-title" hidden><h2 id="evidence-title">Evidence inspector</h2><div id="evidence"></div></section>`}
</main><script nonce="${nonce}" src="${asset('main.js')}"></script></body></html>`;
}

export function activate(context: vscode.ExtensionContext) {
    let backend: Backend | undefined;
    const projectKey = 'backendProjectPath';
    const media = vscode.Uri.joinPath(context.extensionUri, 'media');
    const views = new Set<Post>();
    let panel: vscode.WebviewPanel | undefined;
    let selected: string | null = null;
    let followedJob: { id: string; live: boolean } | undefined;
    let previousJob: string | undefined;
    let refreshInProgress = false;
    let refreshAgain = false;
    let revision = 0;
    let wasConnected = false;
    let restartAttempted = false;
    let geminiKeyCleared = false;

    async function providerConfig(): Promise<ProviderConfig> {
        const configuration = vscode.workspace.getConfiguration('incidentCommander');
        const modeInspect = configuration.inspect<string>('reasoningMode');
        const explicitMode = modeInspect?.globalValue ?? modeInspect?.workspaceValue ?? modeInspect?.workspaceFolderValue;
        const reasoningMode: ReasoningProvider | undefined =
            explicitMode === 'offline' || explicitMode === 'gemini' || explicitMode === 'openai'
                ? explicitMode : undefined;
        const modelInspect = configuration.inspect<string>('geminiModel');
        const explicitModel = (modelInspect?.globalValue ?? modelInspect?.workspaceValue ?? modelInspect?.workspaceFolderValue ?? '').trim();
        const openaiModel = configuration.get<string>('openaiModel', '').trim();
        const geminiApiKey = context.extensionMode === vscode.ExtensionMode.Test
            ? undefined : (await context.secrets.get(geminiSecretKey))?.trim();
        return {
            reasoningMode,
            geminiModel: explicitModel || undefined,
            geminiApiKey: geminiApiKey || undefined,
            geminiKeyCleared: !geminiApiKey && geminiKeyCleared,
            openaiModel: openaiModel || undefined,
        };
    }

    async function localBackend(): Promise<Backend> {
        const configuration = vscode.workspace.getConfiguration('incidentCommander');
        const configured = configuration.get<string>('projectPath')?.trim();
        const root = configured ? projectPath(configured) : locateProject([
            ...(vscode.workspace.workspaceFolders ?? []).filter(folder => folder.uri.scheme === 'file')
                .map(folder => folder.uri.fsPath),
            path.dirname(context.extensionPath), context.globalState.get<string>(projectKey),
        ]);
        if (!root) throw new Error(configured
            ? 'The configured Project Path is invalid. Use Locate project to select the prepared repository.'
            : 'Locate the prepared AI Incident Commander repository to start the backend.');
        const port = configuration.get('backendPort', 8765);
        const basePort = configuration.get('testbedBasePort', 8810);
        const provider = await providerConfig();
        if (!backend || path.relative(backend.options.root, root) !== '' ||
            backend.options.port !== port || backend.options.basePort !== basePort) {
            backend?.dispose();
            const dataDir = context.extensionMode === vscode.ExtensionMode.Test
                ? path.join(context.globalStorageUri.fsPath, 'backend') : undefined;
            backend = new Backend({ root, port, basePort, dataDir, provider });
            selected = null;
            previousJob = undefined;
            followedJob = undefined;
            wasConnected = false;
            restartAttempted = false;
        } else {
            backend.updateProvider(provider);
        }
        const remembered = context.globalState.get<string>(projectKey);
        if (!remembered || path.relative(remembered, root) !== '') await context.globalState.update(projectKey, root);
        return backend;
    }

    async function broadcast(value: unknown) {
        await Promise.allSettled([...views].map(post => post(value)));
    }

    async function refresh() {
        if (refreshInProgress) {
            refreshAgain = true;
            return;
        }
        refreshInProgress = true;
        const currentRevision = revision;
        try {
            const client = await localBackend();
            let health;
            try {
                health = await client.health();
            } catch (error) {
                if (!(error instanceof BackendUnavailable) || !wasConnected || restartAttempted) throw error;
                restartAttempted = true;
                health = await client.ensure();
            }
            wasConnected = true;
            restartAttempted = false;
            const [testbed, incidents, job] = await Promise.all([
                client.request<unknown>('/testbed'),
                client.request<Incident[]>('/incidents'),
                client.request<Job | null>('/jobs/latest'),
            ]);
            if (currentRevision !== revision) return;
            if (job?.state === 'completed' && job.id === followedJob?.id) {
                selected = followedJob.live ? null : job.incident_ids[0] ?? null;
                followedJob = undefined;
                previousJob = job.id;
            } else if (job?.state === 'completed' && job.id !== previousJob) {
                if (selected === null) selected = job.incident_ids[0] ?? null;
                previousJob = job.id;
            }
            if (selected && !incidents.some(incident => incident.id === selected)) selected = null;
            const selection = selected;
            const suffix = selection ? `?incident_id=${selection}` : '';
            const [graph, telemetry, changes] = await Promise.all([
                client.request<unknown>(`/graph${suffix}`),
                client.request<unknown>(`/telemetry${suffix}`, { optional: true }),
                selection ? Promise.resolve([]) : client.request<unknown>('/telemetry/changes'),
            ]);
            if (currentRevision === revision) {
                await broadcast({
                    type: 'state', health, testbed, incidents, job, selected: selection, graph, telemetry, changes,
                    providerConfig: {
                        reasoningMode: health.provider_status?.provider ?? client.options.provider?.reasoningMode ?? 'offline',
                        geminiModel: health.provider_status?.model ?? client.options.provider?.geminiModel ?? '',
                    },
                });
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
        await (await localBackend()).ensure();
        restartAttempted = false;
        await refresh();
    }

    async function reloadBackendWithConfig() {
        const client = await localBackend();
        await client.restart();
        restartAttempted = false;
        await refresh();
    }

    async function configureGeminiKey() {
        const key = await vscode.window.showInputBox({
            title: 'Configure Google Gemini API Key',
            prompt: 'Enter your Google Gemini API key (stored securely in VS Code SecretStorage)',
            password: true,
            ignoreFocusOut: true,
            validateInput: value => value.trim() ? undefined : 'Enter a non-empty Gemini API key.',
        });
        if (!key) return;
        geminiKeyCleared = false;
        await context.secrets.store(geminiSecretKey, key.trim());
        await reloadBackendWithConfig();
        void vscode.window.showInformationMessage('Gemini API key saved in VS Code SecretStorage.');
    }

    async function clearGeminiKey() {
        geminiKeyCleared = true;
        await context.secrets.delete(geminiSecretKey);
        await reloadBackendWithConfig();
        void vscode.window.showInformationMessage('Stored Gemini API key cleared.');
    }

    async function testProvider() {
        const client = await localBackend();
        await client.ensure();
        const result = await client.request<{ ok: boolean; provider_status: { detail: string; available_models?: string[] }; latency_ms?: number | null }>(
            '/provider/test', { method: 'POST', timeout: 15000 },
        );
        await broadcast({ type: 'providerTest', result });
        await refresh();
        return result;
    }

    async function chooseProject(chooseFolder: ChooseFolder = () => vscode.window.showOpenDialog({
            canSelectFolders: true, canSelectFiles: false, canSelectMany: false, openLabel: 'Use project',
        })) {
        const folders = await chooseFolder();
        if (!folders?.length) return;
        const root = projectPath(folders[0].fsPath);
        if (!root) throw new Error('Select the AI Incident Commander folder containing backend, testbed and requirements.txt.');
        const configuration = vscode.workspace.getConfiguration('incidentCommander');
        await configuration.update('projectPath', root, vscode.ConfigurationTarget.Global);
        await connect();
    }

    async function handle(message: Message, post: Post, chooseFolder?: ChooseFolder) {
        switch (message.type) {
            case 'ready': case 'connect':
                await connect();
                return;
            case 'refresh':
                await refresh();
                return;
            case 'locate':
                await chooseProject(chooseFolder);
                return;
            case 'dashboard':
                await vscode.commands.executeCommand(openCommand);
                return;
            case 'configureGeminiKey':
                await configureGeminiKey();
                return;
            case 'clearGeminiKey':
                await clearGeminiKey();
                return;
            case 'testProvider':
                await testProvider();
                return;
            case 'setProvider': {
                const configuration = vscode.workspace.getConfiguration('incidentCommander');
                await configuration.update('reasoningMode', message.reasoningMode, vscode.ConfigurationTarget.Global);
                await configuration.update('geminiModel', message.geminiModel, vscode.ConfigurationTarget.Global);
                await reloadBackendWithConfig();
                return;
            }
            case 'select':
                selected = message.id;
                revision += 1;
                await refresh();
                return;
            case 'evidence':
                await post({ type: 'evidence', record: await (await localBackend()).request(`/evidence/${message.id}`) });
                return;
            case 'report': {
                const client = await localBackend();
                const report = await client.request<string>(`/incidents/${message.id}/report`);
                const directory = path.join(client.dataDir, 'reports');
                await mkdir(directory, { recursive: true });
                const file = path.join(directory, `incident-${message.id}.md`);
                await writeFile(file, report, 'utf8');
                await vscode.window.showTextDocument(vscode.Uri.file(file), { preview: false });
                void vscode.window.showInformationMessage(`Report saved to ${file}`);
                return;
            }
            case 'ask':
                await post({ type: 'answer', incidentId: message.id, ...await (await localBackend()).request<object>(`/incidents/${message.id}/ask`, {
                    method: 'POST', body: { question: message.question }, timeout: 15000,
                }) });
                return;
            case 'review':
                await (await localBackend()).request(`/incidents/${message.id}`, { method: 'PATCH', body: { status: message.status } });
                await refresh();
                return;
            default: {
                const route = message.type === 'investigate' ? `/incidents/${message.id}/investigate`
                    : `/testbed/${message.type === 'scenario' ? 'scenarios' : message.type}`;
                const job = await (await localBackend()).request<Job>(route, {
                    method: 'POST', body: message.type === 'scenario' ? { scenario: message.scenario } : undefined,
                });
                followedJob = { id: job.id, live: ['restore', 'stop', 'start'].includes(message.type) };
                await refresh();
            }
        }
    }

    async function dispatch(raw: unknown, post: Post, chooseFolder?: ChooseFolder) {
        const message = parse(raw);
        if (!message) return;
        try {
            await handle(message, post, chooseFolder);
        } catch (error) {
            await post({
                type: message.type === 'connect' || message.type === 'ready' ? 'disconnected' : 'error',
                message: (error as Error).message,
            });
        }
    }

    function attach(webview: vscode.Webview, sidebar: boolean) {
        const post = (value: unknown) => webview.postMessage(value);
        views.add(post);
        webview.options = { enableScripts: true, localResourceRoots: [media] };
        const listener = webview.onDidReceiveMessage(raw => void dispatch(raw, post));
        webview.html = html(webview, media, sidebar);
        return () => { listener.dispose(); views.delete(post); };
    }

    context.subscriptions.push(
        { dispose: () => backend?.dispose() },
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
        vscode.commands.registerCommand(locateCommand, () => chooseProject()),
        vscode.commands.registerCommand(configureKeyCommand, configureGeminiKey),
        vscode.commands.registerCommand(clearKeyCommand, clearGeminiKey),
        vscode.commands.registerCommand(testProviderCommand, async () => {
            try {
                const result = await testProvider();
                if (result.ok) {
                    void vscode.window.showInformationMessage(result.provider_status.detail);
                } else {
                    void vscode.window.showWarningMessage(result.provider_status.detail);
                }
            } catch (error) {
                void vscode.window.showErrorMessage((error as Error).message);
            }
        }),
    );
    const api = { connect, health: async () => (await localBackend()).health() };
    if (context.extensionMode !== vscode.ExtensionMode.Test) return api;
    return {
        ...api,
        testing: {
            observe(post: Post) {
                views.add(post);
                return () => views.delete(post);
            },
            dispatch,
            dataDir: async () => (await localBackend()).dataDir,
            shutdown: () => backend?.dispose(),
        },
    };
}
