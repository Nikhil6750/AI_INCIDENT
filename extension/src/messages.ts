export const scenarios = [
    ['normal', 'Normal operation'],
    ['payment-latency', 'Payment Service high latency'],
    ['payment-database', 'Payment database connectivity failure'],
    ['inventory-unavailable', 'Inventory Service unavailable'],
    ['cascade', 'Cascading timeout'],
    ['configuration-regression', 'Checkout configuration regression'],
] as const;

type Scenario = typeof scenarios[number][0];
export type Message =
    | { type: 'ready' | 'refresh' | 'connect' | 'locate' | 'dashboard' | 'start' | 'stop' | 'restore' }
    | { type: 'scenario'; scenario: Scenario }
    | { type: 'select'; id: string | null }
    | { type: 'investigate' | 'report' | 'evidence'; id: string }
    | { type: 'review'; id: string; status: 'reviewed' | 'closed' }
    | { type: 'ask'; id: string; question: string };

function validId(id: unknown): id is string {
    return typeof id === 'string' && /^[a-f0-9]{32}$/.test(id);
}

export function parse(raw: unknown): Message | undefined {
    if (!raw || typeof raw !== 'object') return undefined;
    const value = raw as Record<string, unknown>;
    switch (value.type) {
        case 'ready': case 'refresh': case 'connect': case 'locate': case 'dashboard':
        case 'start': case 'stop': case 'restore':
            return { type: value.type };
        case 'scenario': {
            const scenario = scenarios.find(([id]) => id === value.scenario)?.[0];
            return scenario ? { type: value.type, scenario } : undefined;
        }
        case 'select':
            return value.id === null || validId(value.id) ? { type: value.type, id: value.id } : undefined;
        case 'investigate': case 'report': case 'evidence':
            return validId(value.id) ? { type: value.type, id: value.id } : undefined;
        case 'review':
            return validId(value.id) && (value.status === 'reviewed' || value.status === 'closed')
                ? { type: value.type, id: value.id, status: value.status } : undefined;
        case 'ask': {
            const question = typeof value.question === 'string' ? value.question.trim() : '';
            return validId(value.id) && question.length >= 1 && question.length <= 500
                ? { type: value.type, id: value.id, question } : undefined;
        }
        default:
            return undefined;
    }
}
