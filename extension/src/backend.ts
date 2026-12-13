import { ChildProcess, spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { appendFile, mkdir, readFile, realpath } from 'node:fs/promises';
import { request as httpRequest } from 'node:http';
import * as path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

export type ProviderConfig = {
    reasoningMode?: 'offline' | 'gemini' | 'openai';
    geminiModel?: string;
    geminiApiKey?: string;
    geminiKeyCleared?: boolean;
    openaiModel?: string;
};

export type ProviderStatus = {
    provider: 'offline' | 'gemini' | 'openai';
    state: 'offline' | 'not_configured' | 'configured' | 'connected' | 'unavailable';
    model?: string | null;
    key_configured: boolean;
    detail: string;
    last_checked_at?: string | null;
    last_latency_ms?: number | null;
    last_usage?: Record<string, number> | null;
    available_models?: string[];
};

type BackendOptions = { root: string; port: number; basePort: number; dataDir?: string; provider?: ProviderConfig };
type RequestOptions = { method?: string; body?: unknown; timeout?: number; optional?: boolean };
type Health = { service: string; reasoning: string; state_key: string; provider_status?: ProviderStatus };

export class BackendUnavailable extends Error {}

export class Backend {
    private child?: ChildProcess;
    private starting?: Promise<Health>;
    private disposed = false;

    constructor(readonly options: BackendOptions) {}

    get dataDir(): string {
        return this.options.dataDir ?? path.join(this.options.root, '.local');
    }

    get ownsProcess(): boolean {
        return Boolean(this.child);
    }

    updateProvider(provider: ProviderConfig) {
        this.options.provider = { ...provider };
    }

    private childEnv(): NodeJS.ProcessEnv {
        const env: NodeJS.ProcessEnv = { ...process.env };
        const provider = this.options.provider;
        if (!provider) return env;
        if (provider.reasoningMode) env.AIC_REASONING = provider.reasoningMode;
        if (provider.geminiModel) env.AIC_GEMINI_MODEL = provider.geminiModel;
        if (provider.geminiApiKey !== undefined) {
            env.GEMINI_API_KEY = provider.geminiApiKey;
        } else if (provider.geminiKeyCleared) {
            env.GEMINI_API_KEY = '';
        }
        if (provider.openaiModel) {
            env.AIC_OPENAI_MODEL = provider.openaiModel;
        }
        return env;
    }

    async request<T>(route: string, options: RequestOptions = {}): Promise<T> {
        const { method = 'GET', body, timeout = 3500, optional = false } = options;
        const headers: Record<string, string> = {};
        if (method !== 'GET') {
            await this.health();
            try {
                headers['X-Incident-Session'] = (await readFile(
                    path.join(this.dataDir, `session-${this.options.port}.key`), 'utf8')).trim();
            } catch {
                throw new Error('The local session file is unavailable. Check the project path and reconnect.');
            }
        }
        const payload = body === undefined ? undefined : JSON.stringify(body);
        if (payload !== undefined) {
            headers['Content-Type'] = 'application/json';
            headers['Content-Length'] = String(Buffer.byteLength(payload));
        }
        let response: { status: number; mime: string; text: string };
        try {
            // Use a direct loopback socket instead of the host's proxy-aware global fetch.
            response = await new Promise((resolve, reject) => {
                const request = httpRequest({
                    hostname: '127.0.0.1', port: this.options.port, path: route,
                    method, headers, agent: false, signal: AbortSignal.timeout(timeout),
                }, reply => {
                    const chunks: Buffer[] = [];
                    reply.on('data', (chunk: Buffer) => chunks.push(chunk));
                    reply.once('error', reject);
                    reply.once('end', () => resolve({
                        status: reply.statusCode ?? 0,
                        mime: reply.headers['content-type'] ?? '',
                        text: Buffer.concat(chunks).toString('utf8'),
                    }));
                });
                request.once('error', reject);
                request.end(payload);
            });
        } catch {
            throw new BackendUnavailable(`Cannot reach AI Incident Commander on loopback port ${this.options.port}.`);
        }
        if (response.status === 404 && optional) return null as T;
        if (response.status < 200 || response.status >= 300) {
            if (route === '/health') throw this.portConflict();
            let detail: unknown;
            try { detail = JSON.parse(response.text)?.detail; } catch { /* A foreign service may return plain text. */ }
            throw new Error(typeof detail === 'string' ? detail : `Backend returned HTTP ${response.status}.`);
        }
        const value = response.mime.includes('application/json') ? JSON.parse(response.text) : response.text;
        return value as T;
    }

    async health(timeout = 1800): Promise<Health> {
        const health = await this.request<Health>('/health', { timeout });
        if (health?.service !== 'AI Incident Commander') throw this.portConflict();
        const directory = await realpath(this.dataDir).catch(() => this.dataDir);
        const normalized = process.platform === 'win32' ? directory.toLowerCase() : directory;
        if (health.state_key !== createHash('sha256').update(normalized).digest('hex')) {
            throw new Error(`Port ${this.options.port} is serving another checkout or an older backend. Stop that backend or change Backend Port.`);
        }
        return health;
    }

    private portConflict(): Error {
        return new Error(`Port ${this.options.port} is in use by another application. Change Backend Port in Incident Commander settings.`);
    }

    ensure(): Promise<Health> {
        if (!this.starting) {
            this.starting = this.connectOrStart().finally(() => { this.starting = undefined; });
        }
        return this.starting;
    }

    async restart(): Promise<Health> {
        if (this.starting) await this.starting.catch(() => undefined);
        if (!this.child) {
            try {
                await this.health(1000);
                throw new Error('Backend is running outside this VS Code window. Stop that backend and click Reconnect to reload AI provider settings.');
            } catch (error) {
                if (!(error instanceof BackendUnavailable)) throw error;
            }
            return this.ensure();
        }
        const old = this.child;
        await new Promise<void>(resolve => {
            let settled = false;
            const finish = () => {
                if (settled) return;
                settled = true;
                resolve();
            };
            const timer = setTimeout(() => {
                old.kill();
                setTimeout(finish, 400);
            }, 4000);
            old.once('close', () => {
                clearTimeout(timer);
                finish();
            });
            old.stdin?.end();
        });
        if (this.child === old) this.child = undefined;
        return this.ensure();
    }

    private async connectOrStart(): Promise<Health> {
        try {
            return await this.health();
        } catch (error) {
            if (!(error instanceof BackendUnavailable)) throw error;
        }
        if (this.disposed) throw new Error('This Incident Commander window has closed.');
        const { root, port, basePort } = this.options;
        if (!Number.isInteger(port) || !Number.isInteger(basePort) || port < 1024 || port > 65535 ||
            basePort < 1024 || basePort > 65531 || (port >= basePort && port < basePort + 5)) {
            throw new Error('Choose valid, non-overlapping Backend Port and Testbed Base Port settings.');
        }
        const python = process.platform === 'win32'
            ? path.join(root, '.venv', 'Scripts', 'python.exe')
            : path.join(root, '.venv', 'bin', 'python');
        if (!existsSync(python)) {
            throw new Error(`Python environment missing in ${root}. Run scripts/setup.ps1 once, then reconnect.`);
        }
        await mkdir(this.dataDir, { recursive: true });
        if (this.disposed) throw new Error('This Incident Commander window has closed.');
        let startupError = '';
        if (!this.child) {
            const child = spawn(python, ['-m', 'backend.app.main', '--watch-stdin',
                '--port', String(port), '--testbed-base-port', String(basePort), '--data-dir', this.dataDir],
            { cwd: root, env: this.childEnv(), windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
            this.child = child;
            const clear = () => { if (this.child === child) this.child = undefined; };
            child.once('error', error => { startupError = error.message; clear(); });
            child.once('close', clear);
            child.stdin?.on('error', () => undefined);
            const log = (chunk: Buffer) => {
                const text = chunk.toString();
                if (text.includes('is in use')) startupError = this.portConflict().message;
                void appendFile(path.join(this.dataDir, 'backend.log'), chunk).catch(() => undefined);
            };
            child.stdout?.on('data', log);
            child.stderr?.on('data', log);
        }
        const deadline = Date.now() + 23000;
        let afterExit = 0;
        while (!this.disposed && Date.now() < deadline && (this.child || afterExit++ < 4)) {
            try { return await this.health(1000); } catch (error) {
                if (!(error instanceof BackendUnavailable)) throw error;
                await delay(200);
            }
        }
        throw new Error(startupError || `Backend startup failed on port ${port}. See ${path.join(this.dataDir, 'backend.log')}.`);
    }

    dispose() {
        this.disposed = true;
        this.child?.stdin?.end();
    }
}
