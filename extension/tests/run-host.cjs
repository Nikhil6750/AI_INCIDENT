const { copyFileSync, existsSync, mkdtempSync, mkdirSync, readdirSync, realpathSync, rmSync } = require('node:fs');
const path = require('node:path');
const { runTests } = require('@vscode/test-electron');

async function main() {
    const extensionDevelopmentPath = realpathSync(path.resolve(__dirname, '..'));
    const project = path.dirname(extensionDevelopmentPath);
    const local = path.join(project, '.local');
    mkdirSync(local, { recursive: true });
    const profile = mkdtempSync(path.join(local, 'vscode-host-test-'));
    const installed = process.env.LOCALAPPDATA
        ? path.join(process.env.LOCALAPPDATA, 'Programs', 'Microsoft VS Code', 'Code.exe') : '';
    const executable = process.env.AIC_VSCODE_EXECUTABLE || (existsSync(installed) ? installed : undefined);
    delete process.env.ELECTRON_RUN_AS_NODE;
    try {
        await runTests({
            vscodeExecutablePath: executable,
            extensionDevelopmentPath,
            extensionTestsPath: path.join(__dirname, 'host-suite.cjs'),
            launchArgs: ['--user-data-dir', profile, '--extensions-dir', path.join(profile, 'extensions'),
                '--skip-welcome', '--skip-release-notes', '--disable-extensions'],
            extensionTestsEnv: { AIC_REASONING: 'offline' },
        });
    } catch (error) {
        const runtime = path.join(profile, 'User', 'globalStorage', 'nikhil6750.ai-incident-commander', 'backend');
        if (existsSync(runtime)) {
            const diagnostics = mkdtempSync(path.join(local, 'vscode-host-diagnostics-'));
            const workers = path.join(runtime, 'testbed');
            const workerLogs = existsSync(workers) ? readdirSync(workers)
                .filter(name => name.endsWith('.log')).map(name => path.join(workers, name)) : [];
            for (const file of [path.join(runtime, 'backend.log'), ...workerLogs]) {
                if (existsSync(file)) copyFileSync(file, path.join(diagnostics, path.basename(file)));
            }
            console.error(`Saved process logs to ${diagnostics}`);
        }
        throw error;
    } finally {
        // The generated profile is a direct child of this project's local runtime directory.
        if (existsSync(profile)) {
            const runtime = realpathSync(local);
            const target = realpathSync(profile);
            if (path.dirname(runtime) === project && path.dirname(target) === runtime) {
                rmSync(target, { recursive: true, force: true, maxRetries: 5 });
            }
        }
    }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
