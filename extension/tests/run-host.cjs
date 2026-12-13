const { existsSync, mkdtempSync, mkdirSync, rmSync } = require('node:fs');
const path = require('node:path');
const { runTests } = require('@vscode/test-electron');

async function main() {
    const extensionDevelopmentPath = path.resolve(__dirname, '..');
    const local = path.join(extensionDevelopmentPath, '..', '.local');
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
    } finally {
        // The generated profile is a direct child of this project's local runtime directory.
        if (path.dirname(profile) === local) rmSync(profile, { recursive: true, force: true, maxRetries: 5 });
    }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
