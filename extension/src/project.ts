import { existsSync, realpathSync } from 'node:fs';
import * as path from 'node:path';

export function projectPath(value: string | undefined): string | undefined {
    if (!value?.trim() || !path.isAbsolute(value.trim())) return undefined;
    const root = path.normalize(value.trim());
    const required = ['requirements.txt', path.join('backend', 'app', 'main.py'), path.join('testbed', 'service.py')];
    if (!required.every(file => existsSync(path.join(root, file)))) return undefined;
    return realpathSync(root);
}

export function locateProject(paths: Array<string | undefined>): string | undefined {
    for (const candidate of paths) {
        const root = projectPath(candidate);
        if (root) return root;
    }
    return undefined;
}
