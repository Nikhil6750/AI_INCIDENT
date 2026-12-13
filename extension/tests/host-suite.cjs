const assert = require('node:assert/strict');
const vscode = require('vscode');

async function run() {
    const extension = vscode.extensions.getExtension('nikhil6750.ai-incident-commander');
    assert.ok(extension, 'development extension discovered');
    const api = await extension.activate();
    const commands = await vscode.commands.getCommands(true);
    assert.ok(commands.includes('incidentCommander.open'));
    assert.ok(commands.includes('incidentCommander.connect'));
    await vscode.commands.executeCommand('incidentCommander.open');
    await api.connect();
    assert.equal((await api.health()).service, 'AI Incident Commander');
    await vscode.commands.executeCommand('workbench.view.extension.incidentCommander');
    await vscode.commands.executeCommand('incidentCommander.sidebar.focus');
    assert.ok(extension.isActive);
    console.log('PASS: command registration, real backend connection, editor webview and Activity Bar view');
}

module.exports = { run };
