/* global acquireVsCodeApi */
(() => {
    const vscode = acquireVsCodeApi();
    const byId = id => document.getElementById(id);
    const send = (type, payload = {}) => vscode.postMessage({ type, ...payload });
    const time = stamp => new Date(stamp).toLocaleTimeString();
    const number = (value, digits = 1) => Number(value).toFixed(digits);
    const node = (tag, content) => {
        const element = document.createElement(tag);
        if (content !== undefined) element.textContent = content;
        return element;
    };
    const list = values => {
        const result = node('ul');
        values.forEach(value => result.append(node('li', value)));
        return result;
    };
    const details = title => {
        const result = node('details');
        result.append(node('summary', title));
        return result;
    };
    const heading = (container, title) => container.append(node('h3', title));
    let data;
    let selected;
    let busy = false;
    let chatPending = false;
    let providerPending = false;
    let online = false;
    let connectedOnce = false;
    let connectionError = false;
    let lastJob = '';
    let lastRendered = '';
    let lastProviderKey = '';

    function refs(ids) {
        const result = node('div');
        result.className = 'refs';
        for (const id of ids ?? []) {
            const button = node('button', id.slice(0, 8));
            button.type = 'button';
            button.className = 'secondary';
            button.title = id;
            button.addEventListener('click', () => {
                send('evidence', { id });
            });
            result.append(button);
        }
        return result;
    }

    function sectionText(container, title, text) {
        heading(container, title);
        container.append(node('p', text));
    }

    function sectionList(container, title, values) {
        if (values.length) {
            heading(container, title);
            container.append(list(values));
        }
    }

    const svg = (tag, attributes, text) => {
        const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
        for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
        if (text !== undefined) element.textContent = text;
        return element;
    };

    function graph(topology, snapshot, incident) {
        const container = byId('graph');
        if (!container) return;
        const { nodes, edges, suspected_service: suspect, affected_services: affected = [] } = topology;
        container.replaceChildren();
        byId('service-detail').textContent = '';
        if (!nodes.length) {
            container.append(node('p', 'No service evidence yet.'));
            return;
        }
        const depth = new Map(nodes.map(service => [service.service, 0]));
        for (let iteration = 0; iteration < nodes.length - 1; iteration += 1) {
            for (const edge of edges) {
                depth.set(edge.target, Math.min(nodes.length - 1,
                    Math.max(depth.get(edge.target), depth.get(edge.source) + 1)));
            }
        }
        const layers = new Map();
        for (const service of nodes) {
            const level = depth.get(service.service);
            if (!layers.has(level)) layers.set(level, []);
            layers.get(level).push(service);
        }
        const columns = [...layers.keys()].sort((a, b) => a - b);
        const width = Math.max(490, columns.length * 142);
        const height = Math.max(95, ...[...layers.values()].map(column => column.length * 43 + 16));
        const chart = svg('svg', { viewBox: `0 0 ${width} ${height}`, role: 'group', 'aria-label': 'Observed service calls' });
        const definitions = svg('defs', {});
        const arrow = svg('marker', { id: 'arrow', viewBox: '0 0 10 10', refX: 9, refY: 5,
            markerWidth: 6, markerHeight: 6, orient: 'auto-start-reverse' });
        arrow.append(svg('path', { d: 'M0 0L10 5L0 10z', class: 'arrow' }));
        definitions.append(arrow);
        chart.append(definitions);
        const positions = new Map();
        columns.forEach((level, index) => layers.get(level).forEach((service, row, stack) => {
            const x = columns.length === 1 ? width / 2 : 62 + index * (width - 124) / (columns.length - 1);
            positions.set(service.service, { x, y: height / 2 + (row - (stack.length - 1) / 2) * 43 });
        }));
        const records = snapshot?.records ?? [];
        const verified = new Set((incident?.candidates ?? []).flatMap(candidate =>
            candidate.verification.filter(result => result.status === 'verified').flatMap(result => result.claim.evidence_ids)));
        function inspect(title, facts, refsFor) {
            const output = byId('service-detail');
            output.replaceChildren(node('h3', title), node('p', facts));
            const samples = [...new Set(refsFor)].slice(0, 10);
            if (samples.length) output.append(node('p', `${samples.filter(id => verified.has(id)).length} cited samples verified`), refs(samples));
        }
        function interactive(element, name, action) {
            element.setAttribute('tabindex', '0');
            element.setAttribute('role', 'button');
            element.setAttribute('aria-label', name);
            element.addEventListener('click', action);
            element.addEventListener('keydown', event => {
                if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault();
                    action();
                }
            });
        }
        for (const edge of edges) {
            const from = positions.get(edge.source);
            const to = positions.get(edge.target);
            if (!from || !to) continue;
            const horizontal = from.x !== to.x;
            const x1 = from.x + (horizontal ? Math.sign(to.x - from.x) * 48 : 0);
            const x2 = to.x - (horizontal ? Math.sign(to.x - from.x) * 49 : 0);
            const y1 = from.y + (horizontal ? 0 : 16);
            const y2 = to.y - (horizontal ? 0 : 17);
            const relationship = `${edge.source} → ${edge.target}`;
            const label = `${relationship} · ${edge.calls} calls · ${edge.failures} failed`;
            const link = svg('g', { class: 'edge-control' });
            link.append(svg('title', {}, label), svg('line', { x1, y1, x2, y2, class: 'edge-target' }),
                svg('line', { x1, y1, x2, y2, 'marker-end': 'url(#arrow)',
                    class: edge.failures ? 'edge affected' : 'edge' }));
            interactive(link, label, () => {
                const ids = new Set(edge.evidence_ids);
                const spans = records.filter(record => ids.has(record.id));
                const traceIds = new Set(spans.map(record => record.trace_id));
                const related = records.filter(record => traceIds.has(record.trace_id) &&
                    [edge.source, edge.target].includes(record.service) && record.kind === 'log' && record.level === 'error');
                const durations = spans.map(record => record.duration_ms).filter(value => value !== null);
                const timing = durations.length ? ` · up to ${number(Math.max(...durations))} ms` : '';
                inspect(relationship, `${edge.calls} observed calls · ${edge.failures} failed${timing}`,
                    [...edge.evidence_ids.filter(id => verified.has(id)), ...related.map(record => record.id), ...edge.evidence_ids]);
            });
            chart.append(link);
        }
        for (const service of nodes) {
            const { x, y } = positions.get(service.service);
            const state = service.service === suspect ? 'suspected'
                : affected.includes(service.service) || ['degraded', 'critical'].includes(service.state) ? 'affected'
                    : service.state === 'healthy' ? 'healthy' : 'unknown';
            const label = `${service.service} · ${state === 'suspected' ? 'suspected cause' : state}`;
            const group = svg('g', { class: `graph-node ${state}` });
            group.append(svg('title', {}, label));
            group.append(svg('rect', { x: x - 48, y: y - 15, width: 96, height: 30, rx: 5 }));
            group.append(svg('circle', { cx: x - 36, cy: y, r: 4 }));
            group.append(svg('text', { x: x + 7, y: y + 4, 'text-anchor': 'middle' }, service.service));
            interactive(group, label, () => {
                const metric = snapshot?.metrics.find(row => row.service === service.service);
                const serviceRows = records.filter(record => record.service === service.service);
                const timing = metric ? ` · ${metric.count} requests · ${number(metric.p95_ms)} ms p95 · ${number(metric.error_rate * 100)}% errors` : '';
                inspect(label, `Observed health · ${service.state}${timing}`, [
                    ...serviceRows.filter(record => verified.has(record.id)).map(record => record.id),
                    ...(service.probe ? [service.probe.id] : []),
                    ...serviceRows.filter(record => record.kind === 'log' && record.level === 'error').map(record => record.id),
                    ...(metric?.evidence_ids ?? []),
                ]);
            });
            chart.append(group);
        }
        container.append(chart);
        const legend = node('div');
        legend.className = 'legend';
        for (const [state, text] of [['healthy', 'Healthy'], ['suspected', 'Suspected cause'],
            ['affected', 'Affected'], ['unknown', 'Unknown']]) {
            const item = node('span', text);
            item.className = `health ${state}`;
            legend.append(item);
        }
        container.append(legend);
        const hint = node('p', incident ? 'Incident window · Select a service or arrow to inspect evidence.'
            : 'Live testbed window · Select a service or arrow to inspect evidence.');
        hint.className = 'hint';
        container.append(hint);
    }

    function metricChart(series, metric, percent, scaleMax) {
        const width = 440;
        const chart = svg('svg', { viewBox: `0 0 ${width} 115`, role: 'img',
            'aria-label': percent ? 'Error rate by service and second' : 'P95 latency by service and second' });
        chart.append(svg('path', { d: 'M42 9V88H431', class: 'axis' }));
        chart.append(svg('text', { x: 4, y: 14 }, percent ? '100%' : `${number(scaleMax, 0)} ms`));
        chart.append(svg('text', { x: 19, y: 92 }, '0'));
        const windows = [...new Set(series.map(row => row.window.start))].sort();
        if (windows.length) {
            chart.append(svg('text', { x: 42, y: 108 }, time(windows[0])));
            if (windows.length > 1) chart.append(svg('text', { x: 430, y: 108, 'text-anchor': 'end' }, time(windows.at(-1))));
        }
        const services = [...new Set(series.map(row => row.service))].sort();
        services.forEach((service, index) => {
            const values = series.filter(row => row.service === service);
            const points = values.map(row => ({
                x: windows.length === 1 ? 90 + 69 * index : 47 + 380 * windows.indexOf(row.window.start) / (windows.length - 1),
                y: 88 - 79 * row[metric] / scaleMax,
                row,
            }));
            const group = svg('g', { class: `series s${index % 5}` });
            group.append(svg('polyline', { points: points.map(point => `${point.x},${point.y}`).join(' ') }));
            for (const point of points) {
                const circle = svg('circle', { cx: point.x, cy: point.y, r: 3.5 });
                circle.append(svg('title', {}, `${service} · ${time(point.row.window.start)} · ${percent ?
                    number(point.row[metric] * 100) + '%' : number(point.row[metric]) + ' ms'}`));
                group.append(circle);
            }
            chart.append(group);
        });
        return chart;
    }

    function metrics(snapshot) {
        const container = byId('metrics');
        if (!container) return;
        container.replaceChildren();
        if (!snapshot?.metrics.length) {
            container.append(node('p', 'No request metrics in this window.'));
            return;
        }
        const series = snapshot.series.length ? snapshot.series : snapshot.metrics;
        const peak = Math.max(1, ...series.map(row => row.p95_ms));
        const rounding = peak > 100 ? 50 : 10;
        const legend = node('div');
        legend.className = 'legend';
        [...new Set(series.map(row => row.service))].sort().forEach((service, index) => {
            const item = node('span', service);
            item.className = `series-name s${index % 5}`;
            legend.append(item);
        });
        heading(container, 'P95 latency');
        container.append(metricChart(series, 'p95_ms', false, Math.ceil(peak / rounding) * rounding));
        heading(container, 'Error rate');
        container.append(metricChart(series, 'error_rate', true, 1), legend);
        const summary = details('Window totals');
        summary.append(list(snapshot.metrics.map(row =>
            `${row.service} · ${row.count} requests · ${number(row.request_rate)} req/s · ${number(row.p95_ms)} ms p95 · ${number(row.error_rate * 100)}% errors`)));
        container.append(summary);
    }

    function reportModeLabel(result) {
        if (result.mode === 'gemini') return result.model ? `Gemini reasoning · ${result.model}` : 'Gemini reasoning';
        if (result.mode === 'openai') return result.model ? `OpenAI-organized observations · ${result.model}` : 'OpenAI-organized observations';
        if (result.fallback_from) return `Offline fallback (${result.fallback_from} unavailable)`;
        return 'Offline reasoning';
    }

    function answerModeLabel(value) {
        if (value.mode === 'gemini') return value.model ? `Gemini answer · ${value.model}` : 'Gemini answer';
        if (value.mode === 'openai') return 'OpenAI-selected answer';
        if (value.fallback_from) return `Offline fallback answer (${value.fallback_from} unavailable)`;
        return 'Offline answer';
    }

    function report(incident) {
        const container = byId('root-cause');
        if (!container) return;
        container.replaceChildren();
        const result = incident?.report;
        if (!result) {
            container.append(node('p', 'Select an investigated incident to see its findings.'));
            return;
        }
        const status = node('span', reportModeLabel(result));
        status.className = `pill ${result.fallback_from ? 'degraded' : result.mode !== 'offline' ? 'completed' : ''}`.trim();
        container.append(status);
        if (result.fallback_from && result.fallback_reason) {
            container.append(node('p', `Fallback reason: ${result.fallback_reason}`));
        }
        container.append(node('p', result.summary));
        sectionText(container, 'Leading hypothesis', result.explanation);
        sectionText(container, 'Observed impact', result.impact);
        sectionList(container, 'Recommended next checks', result.next_checks);
        sectionList(container, 'Uncertainties', result.uncertainties);
        for (const candidate of incident.candidates) {
            const card = details(`${candidate.service} · score ${candidate.score} · ${candidate.cause}`);
            card.className = 'candidate';
            card.open = false;
            sectionList(card, 'Ranking factors', candidate.reasons);
            sectionList(card, 'Missing or competing evidence', candidate.gaps);
            for (const item of candidate.verification) {
                const observation = node('div');
                observation.className = 'observation';
                const label = node('span', item.status);
                label.className = `pill ${item.status === 'verified' ? 'healthy' : 'critical'}`;
                const { claim } = item;
                const value = typeof claim.value === 'number' ? number(claim.value, 3) : claim.value;
                observation.append(label, node('p', item.status === 'verified'
                    ? `${claim.service} · ${claim.field} · ${value}` : item.reason), refs(claim.evidence_ids));
                card.append(observation);
            }
            container.append(card);
        }
    }

    function telemetry(snapshot, incident, changes) {
        const container = byId('telemetry');
        if (!container) return;
        container.replaceChildren();
        if (!snapshot) {
            container.append(node('p', 'Run normal traffic or a scenario to collect evidence.'));
            return;
        }
        const anomalyList = details(`Detected anomalies (${incident?.anomalies.length ?? 0})`);
        for (const anomaly of incident?.anomalies ?? []) {
            anomalyList.append(node('p', `${time(anomaly.timestamp)} · ${anomaly.service} · ${anomaly.type} · ${anomaly.method} · ${anomaly.severity} · observed ${number(anomaly.observed, 3)}${anomaly.baseline === null ? '' : ` / comparison ${number(anomaly.baseline, 3)}`}`), refs(anomaly.evidence_ids));
        }
        const logs = snapshot.records.filter(row => row.kind === 'log');
        const records = new Map(snapshot.records.map(row => [row.id, row]));
        const logList = details(`Application logs (${logs.length})`);
        for (const row of logs.slice(-60).reverse()) {
            logList.append(node('p', `${time(row.timestamp)} · ${row.service} · ${row.level} · ${row.message}`), refs([row.id]));
        }
        const traces = Object.entries(snapshot.traces);
        const traceList = details(`Distributed traces (${traces.length})`);
        for (const [id, traceIds] of traces.slice(0, 20)) {
            const spans = traceIds.map(key => records.get(key)).filter(row => row?.kind === 'span');
            const traceCard = details(`Trace ${id.slice(0, 12)} · ${spans.length} spans`);
            for (const row of spans.sort((a, b) => a.started_at.localeCompare(b.started_at))) {
                traceCard.append(node('p', `${row.service}${row.peer ? ' → ' + row.peer : ''} · ${row.operation} · ${row.status ?? row.outcome} · ${number(row.duration_ms)} ms · parent ${row.parent_span_id?.slice(0, 8) ?? 'root'}`), refs([row.id]));
            }
            traceList.append(traceCard);
        }
        const timeline = details(`Evidence timeline (${snapshot.records.length})`);
        for (const row of snapshot.records.slice(0, 150)) {
            timeline.append(node('p', `${time(row.timestamp)} · ${row.kind} · ${row.service} · ${row.code ?? row.operation}`), refs([row.id]));
        }
        const quality = details(`Data quality notices (${snapshot.issues.length})`);
        quality.append(list(snapshot.issues));
        container.append(anomalyList, logList, traceList, timeline, quality);
        if (changes?.length) {
            const events = details(`Recent deployment and configuration events (${changes.length})`);
            for (const row of changes) {
                events.append(node('p', `${new Date(row.timestamp).toLocaleString()} · ${row.service} · ${row.message}`),
                    refs([row.id]));
            }
            container.append(events);
        }
    }

    function setButtons() {
        const running = Boolean(data?.testbed.running);
        const active = busy || data?.job?.state === 'running';
        const incident = data?.incidents.find(item => item.id === selected);
        const allowed = {
            start: online && !running && !active, stop: online && !active && (running || data?.testbed.issue),
            run: online && running && !active, restore: online && running && !active,
            investigate: online && incident && !active && ['detected', 'investigation failed', 'findings ready'].includes(incident.status),
            review: online && incident?.status === 'findings ready' && !active,
            close: online && incident && !active && incident.status !== 'closed',
            report: online && incident?.report,
            ask: online && incident?.report && !chatPending,
            'save-provider': online && !active && !providerPending,
            'configure-key': !providerPending,
            'clear-key': !providerPending,
            'test-provider': online && !active && !providerPending,
        };
        for (const [id, enabled] of Object.entries(allowed)) {
            if (byId(id)) byId(id).disabled = !enabled;
        }
        byId('connect').hidden = online;
        if (byId('locate')) byId('locate').hidden = online;
    }

    function renderProvider(health, providerConfig, testResult) {
        const pill = byId('provider-pill');
        const statusText = byId('provider-status');
        const modeSelect = byId('provider-mode');
        const modelInput = byId('gemini-model');
        const modelList = byId('gemini-models');
        const info = testResult?.provider_status ?? health?.provider_status;
        const configKey = JSON.stringify([providerConfig, info?.available_models ?? []]);
        if (modeSelect && providerConfig && document.activeElement !== modeSelect && lastProviderKey !== configKey) {
            modeSelect.value = providerConfig.reasoningMode ?? 'offline';
        }
        if (modelInput && providerConfig && document.activeElement !== modelInput && lastProviderKey !== configKey) {
            modelInput.value = providerConfig.geminiModel ?? '';
        }
        if (modelList && info?.available_models?.length && lastProviderKey !== configKey) {
            modelList.replaceChildren(...info.available_models.map(name => {
                const option = node('option');
                option.value = name;
                return option;
            }));
        }
        lastProviderKey = configKey;
        if (!pill || !statusText || !info) return;
        const providerTitle = info.provider === 'gemini' ? 'Gemini' : info.provider === 'openai' ? 'OpenAI' : 'Offline';
        const pillMap = {
            offline: ['Offline reasoning', ''],
            not_configured: [`${providerTitle} not configured`, 'degraded'],
            configured: [`${providerTitle} configured (unverified)`, 'running'],
            connected: [`${providerTitle} connected`, 'completed'],
            unavailable: [`${providerTitle} unavailable (offline fallback)`, 'failed'],
        };
        const [label, cls] = pillMap[info.state] ?? ['Offline reasoning', ''];
        pill.textContent = label;
        pill.className = `pill ${cls}`.trim();
        const details = [info.detail];
        if (info.provider !== 'offline') {
            details.push(info.key_configured ? 'API key configured' : 'API key missing');
        }
        if (info.last_latency_ms !== null && info.last_latency_ms !== undefined) {
            details.push(`${number(info.last_latency_ms, 0)} ms`);
        }
        if (info.last_usage?.totalTokenCount) {
            details.push(`${info.last_usage.totalTokenCount} tokens`);
        }
        statusText.textContent = details.filter(Boolean).join(' · ');
    }

    function status(value) {
        data = value;
        online = true;
        connectedOnce = true;
        if (connectionError) showError('');
        connectionError = false;
        const { health, testbed, incidents, job, selected: selection, providerConfig } = value;
        byId('connection').textContent = `Local backend connected · ${health.reasoning}`;
        renderProvider(health, providerConfig);
        if (selection !== selected) {
            selected = selection;
            chatPending = false;
            if (byId('answer')) byId('answer').replaceChildren();
            if (byId('evidence')) byId('evidence').textContent = 'Select an evidence reference.';
            if (byId('evidence-panel')) byId('evidence-panel').hidden = true;
        }
        const incident = incidents.find(item => item.id === selected);
        const incidentSelect = byId('incident');
        const incidentKey = incidents.map(item => `${item.id}-${item.status}`).join();
        if (incidentSelect.dataset.key !== incidentKey) {
            incidentSelect.replaceChildren(node('option', 'Live testbed'));
            incidentSelect.firstChild.value = '';
            for (const item of incidents) {
                const option = node('option', `${time(item.detected_at)} · ${item.services.join(', ')} · ${item.status}`);
                option.value = item.id;
                incidentSelect.append(option);
            }
            incidentSelect.dataset.key = incidentKey;
        }
        incidentSelect.value = selected ?? '';
        byId('incident-status').textContent = incident
            ? `${incident.severity} · ${incident.status} · ${incident.services.join(', ')}`
            : 'Showing current testbed telemetry.';
        const healthy = testbed.states.filter(service => service.state === 'healthy').length;
        const unhealthy = testbed.states.some(service => ['critical', 'degraded'].includes(service.state));
        const overview = byId('overview');
        overview.replaceChildren();
        for (const [label, count] of [
            ['System health', testbed.starting ? 'Starting' : !testbed.running ? 'Stopped' : unhealthy ? 'Affected'
                : healthy === testbed.states.length ? 'Healthy' : 'Measuring'],
            ['Services healthy', `${healthy} / ${testbed.states.length}`],
            ['Incidents', incidents.length],
        ]) {
            const item = node('div');
            item.append(node('span', label), node('strong', String(count)));
            overview.append(item);
        }
        const services = node('div');
        services.className = 'service-strip';
        for (const service of testbed.states) {
            const item = node('span', `${service.service}`);
            item.className = `health ${service.state}`;
            item.title = `${service.service} · ${service.state}`;
            services.append(item);
        }
        overview.append(services);
        byId('scenario-status').textContent = testbed.issue || (testbed.scenario
            ? `Active scenario: ${Array.from(byId('scenario').options).find(option => option.value === testbed.scenario)?.textContent} · ${testbed.baseline_windows} training windows`
            : 'Start the testbed to train the normal-operation baseline.');
        const stages = job?.state === 'running' ? job.stages : incident?.stages ?? job?.stages ?? [];
        const currentStep = job?.stages.find(step => step.state === 'running');
        byId('job').textContent = job?.state === 'running' ? currentStep?.detail || 'Operation in progress…'
            : job?.detail || 'No operation started.';
        const stageList = byId('stages');
        stageList.replaceChildren(...stages.map(step => {
            const item = node('li');
            const label = node('span', step.state);
            label.className = `pill ${step.state}`;
            item.append(node('span', step.stage), label);
            item.title = step.detail;
            return item;
        }));
        const renderKey = JSON.stringify([incident, value.graph, value.telemetry, value.changes]);
        if (lastRendered !== renderKey) {
            lastRendered = renderKey;
            if (incident?.findings.length) {
                const findings = details('Tool execution history');
                findings.append(list(incident.findings.map(item => `${item.tool} · ${item.state} · ${item.detail}`)));
                byId('findings').replaceChildren(findings);
            } else {
                byId('findings').replaceChildren();
            }
            graph(value.graph, value.telemetry, incident);
            metrics(value.telemetry);
            report(incident);
            telemetry(value.telemetry, incident, value.changes);
        }
        if (job?.id !== lastJob || job?.state !== 'running') busy = false;
        lastJob = job?.id ?? '';
        if (job?.state === 'failed') showError(job.detail);
        setButtons();
    }

    function showError(message) {
        byId('error').textContent = message;
        byId('error').hidden = !message;
    }

    function perform(type, payload) {
        showError('');
        busy = true;
        setButtons();
        send(type, payload);
    }

    for (const action of ['start', 'stop', 'restore']) byId(action).addEventListener('click', () => perform(action));
    byId('connect').addEventListener('click', () => {
        showError('');
        byId('connection').textContent = 'Connecting to local backend…';
        send('connect');
    });
    byId('locate')?.addEventListener('click', () => send('locate'));
    byId('dashboard')?.addEventListener('click', () => send('dashboard'));
    byId('run').addEventListener('click', () => perform('scenario', { scenario: byId('scenario').value }));
    byId('incident').addEventListener('change', event => send('select', { id: event.target.value || null }));
    byId('investigate').addEventListener('click', () => perform('investigate', { id: selected }));
    byId('review').addEventListener('click', () => perform('review', { id: selected, status: 'reviewed' }));
    byId('close').addEventListener('click', () => perform('review', { id: selected, status: 'closed' }));
    byId('report').addEventListener('click', () => send('report', { id: selected }));
    byId('save-provider')?.addEventListener('click', () => {
        showError('');
        providerPending = true;
        setButtons();
        send('setProvider', {
            reasoningMode: byId('provider-mode')?.value ?? 'offline',
            geminiModel: byId('gemini-model')?.value?.trim() ?? '',
        });
    });
    byId('configure-key')?.addEventListener('click', () => {
        showError('');
        send('configureGeminiKey');
    });
    byId('clear-key')?.addEventListener('click', () => {
        showError('');
        send('clearGeminiKey');
    });
    byId('test-provider')?.addEventListener('click', () => {
        showError('');
        providerPending = true;
        if (byId('provider-status')) byId('provider-status').textContent = 'Testing provider connection…';
        setButtons();
        send('testProvider');
    });
    byId('chat')?.addEventListener('submit', event => {
        event.preventDefault();
        const question = byId('question').value.trim();
        if (!selected || !question) return;
        chatPending = true;
        const turn = node('div');
        turn.className = 'chat-turn';
        turn.append(node('p', question), node('p', 'Checking incident evidence…'));
        byId('answer').append(turn);
        byId('question').value = '';
        setButtons();
        send('ask', { id: selected, question });
    });

    window.addEventListener('message', event => {
        const value = event.data;
        switch (value.type) {
            case 'state':
                providerPending = false;
                status(value);
                break;
            case 'providerTest':
                providerPending = false;
                renderProvider(data?.health, data?.providerConfig, value.result);
                setButtons();
                break;
            case 'disconnected':
                online = false;
                busy = false;
                providerPending = false;
                connectionError = true;
                chatPending = false;
                byId('connection').textContent = 'Backend disconnected';
                showError(value.message);
                setButtons();
                break;
            case 'error':
                busy = false;
                providerPending = false;
                if (chatPending) {
                    chatPending = false;
                    const pending = byId('answer')?.lastElementChild?.lastElementChild;
                    if (pending) pending.textContent = 'Could not answer the question.';
                }
                showError(value.message);
                setButtons();
                break;
            case 'answer': {
                if (value.incidentId && value.incidentId !== selected) break;
                chatPending = false;
                const mode = answerModeLabel(value);
                const transcript = byId('answer');
                const turn = transcript.lastElementChild ?? node('div');
                turn.lastElementChild?.remove();
                turn.append(node('h3', mode), node('p', value.answer), refs(value.evidence_ids));
                if (!turn.parentElement) transcript.append(turn);
                turn.scrollIntoView?.({ behavior: 'instant', block: 'nearest' });
                setButtons();
                break;
            }
            case 'evidence': {
                const record = value.record;
                const detail = node('dl');
                for (const [key, field] of Object.entries(record)) {
                    if (field !== null && field !== undefined) detail.append(node('dt', key.replaceAll('_', ' ')), node('dd', String(field)));
                }
                byId('evidence').replaceChildren(detail);
                const panel = byId('evidence-panel');
                if (panel) {
                    panel.hidden = false;
                    panel.scrollIntoView({ behavior: 'instant', block: 'center' });
                }
                break;
            }
        }
    });
    setButtons();
    byId('connect').hidden = true;
    send('ready');
    window.setInterval(() => {
        if (connectedOnce && document.visibilityState !== 'hidden') send('refresh');
    }, 900);
})();
