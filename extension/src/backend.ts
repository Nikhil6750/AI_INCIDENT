import { ChildProcess, spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { appendFile, readFile } from 'node:fs/promises';
import * as path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

type BackendOptions = { root: string; port: number; basePort: number };
type RequestOptions = { method?: string; body?: unknown; timeout?: number; optional?: boolean };

export class Backend {
    private child?: ChildProcess;
    private starting?: Promise<unknown>;

    constructor(readonly options: BackendOptions) {}

    get dataDir(): string {
        return path.join(this.options.root, '.local');
    }

    async request<T>(route: string, options: RequestOptions = {}): Promise<T> {
        const { method = 'GET', body, timeout = 3500, optional = false } = options;
        const headers: Record<string, string> = {};
        if (method !== 'GET') {
            try {
                headers['X-Incident-Session'] = (await readFile(
                    path.join(this.dataDir, `session-${this.options.port}.key`), 'utf8')).trim();
            } catch {
                throw new Error('The local session file is unavailable. Check the project path and reconnect.');
            }
        }
        if (body !== undefined) headers['Content-Type'] = 'application/json';
        let response: Response;
        try {
            response = await fetch(`http://127.0.0.1:${this.options.port}${route}`, {
                method, headers, body: body === undefined ? undefined : JSON.stringify(body),
                signal: AbortSignal.timeout(timeout), redirect: 'error',
            });
        } catch {
            throw new Error(`Cannot reach AI Incident Commander on loopback port ${this.options.port}.`);
        }
        if (response.status === 404 && optional) return null as T;
        if (!response.ok) {
            const payload = await response.json().catch(() => null) as { detail?: unknown } | null;
            throw new Error(typeof payload?.detail === 'string' ? payload.detail : `Backend returned HTTP ${response.status}.`);
        }
        const value = response.headers.get('content-type')?.includes('application/json')
            ? await response.json() : await response.text();
        return value as T;
    }

    async health() {
        const health = await this.request<{ service: string; reasoning: string }>('/health');
        if (health.service !== 'AI Incident Commander') {
            throw new Error('The configured port belongs to another application.');
        }
        return health;
    }

    ensure() {
        if (!this.starting) {
            this.starting = this.connectOrStart().finally(() => { this.starting = undefined; });
        }
        return this.starting;
    }

    private async connectOrStart() {
        try {
            return await this.health();
        } catch {
            // A process owned by this extension may still be starting.
        }
        const { root, port, basePort } = this.options;
        const python = process.platform === 'win32'
            ? path.join(root, '.venv', 'Scripts', 'python.exe')
            : path.join(root, '.venv', 'bin', 'python');
        if (!existsSync(python) || !existsSync(path.join(root, 'backend', 'app', 'main.py'))) {
            throw new Error('Project setup is missing. Run scripts/setup.ps1 in the AI Incident Commander repository.');
        }
        if (!this.child) {
            const child = spawn(python, ['-m', 'backend.app.main', '--watch-stdin',
                '--port', String(port), '--testbed-base-port', String(basePort), '--data-dir', this.dataDir],
            { cwd: root, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
            this.child = child;
            const clear = () => { if (this.child === child) this.child = undefined; };
            child.once('error', clear);
            child.once('close', clear);
            child.stdin?.on('error', () => undefined);
            const log = (chunk: Buffer) => { void appendFile(path.join(this.dataDir, 'backend.log'), chunk).catch(() => undefined); };
            child.stdout?.on('data', log);
            child.stderr?.on('data', log);
        }
        for (let attempt = 0; attempt < 100 && this.child; attempt += 1) {
            try { return await this.health(); } catch { await delay(200); }
        }
        throw new Error(`Backend startup failed on port ${port}. See .local/backend.log or choose an available port.`);
    }

    dispose() {
        this.child?.stdin?.end();
    }
}
