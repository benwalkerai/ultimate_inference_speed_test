/* Results dashboard: run list, run detail with charts, workload comparison. */

const $ = (id) => document.getElementById(id);

const fmt = (v, digits = 1, suffix = "") =>
    v === null || v === undefined ? "—" : `${Number(v).toFixed(digits)}${suffix}`;

const esc = (s) =>
    String(s ?? "").replace(/[&<>"']/g, (c) => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));

let charts = [];

function destroyCharts() {
    charts.forEach((c) => c.destroy());
    charts = [];
}

function showView(name) {
    ["viewList", "viewDetail", "viewCompare"].forEach((v) => $(v).classList.add("hidden"));
    $(name).classList.remove("hidden");
    destroyCharts();
}

// ---------------------------------------------------------------- run list

async function loadFilters() {
    const [eps, wls] = await Promise.all([
        fetch("/api/endpoints").then((r) => r.json()),
        fetch("/api/workloads").then((r) => r.json()),
    ]);
    for (const [selectId, items, key] of [
        ["filterEndpoint", eps.endpoints || [], "name"],
        ["filterWorkload", wls.workloads || [], "name"],
    ]) {
        const sel = $(selectId);
        sel.innerHTML = '<option value="">All</option>';
        for (const item of items) {
            const opt = document.createElement("option");
            opt.value = item[key];
            opt.textContent = item[key];
            sel.appendChild(opt);
        }
    }
}

async function loadRuns() {
    const params = new URLSearchParams();
    if ($("filterEndpoint").value) params.set("endpoint_name", $("filterEndpoint").value);
    if ($("filterWorkload").value) params.set("workload", $("filterWorkload").value);
    const res = await fetch(`/api/runs?${params}`);
    const data = await res.json();
    const tbody = $("runsTable");
    tbody.innerHTML = "";

    for (const run of data.runs || []) {
        const s = run.summary || {};
        const successPct = s.success_rate !== undefined ? (s.success_rate * 100).toFixed(0) + "%" : "—";
        const conf = s.conformance;
        const confCell = conf
            ? `<span class="badge ${conf.score >= 0.99 ? "good" : conf.score >= 0.5 ? "" : "danger"}" title="${esc(conf.suite)}: ${conf.passed}/${conf.total} passed">${(conf.score * 100).toFixed(0)}%</span>`
            : '<span class="muted">—</span>';
        const tr = document.createElement("tr");
        tr.className = "clickable-row";
        tr.onclick = () => { window.location.hash = `#/run/${run.id}`; };
        tr.innerHTML = `
            <td>${run.id}</td>
            <td class="muted small">${esc((run.started_at || "").slice(0, 19).replace("T", " "))}</td>
            <td>${esc(run.endpoint_name)}</td>
            <td class="muted small">${esc(run.model_name)}</td>
            <td>${run.workload_name ? esc(run.workload_name) : '<span class="muted">custom</span>'}</td>
            <td class="num">${run.num_requests}</td>
            <td class="num">${run.concurrency}</td>
            <td class="num ${s.success_rate >= 0.99 ? "good" : ""}">${successPct}</td>
            <td class="num">${fmt(s.ttft_ms?.p50, 0, " ms")}</td>
            <td class="num">${fmt(s.decode_tps?.p50, 1, " tok/s")}</td>
            <td class="num">${fmt(s.aggregate_output_tps, 1, " tok/s")}</td>
            <td class="num">${confCell}</td>`;
        tbody.appendChild(tr);
    }
    if (!(data.runs || []).length) {
        tbody.innerHTML = '<tr><td colspan="11" class="muted">No runs match these filters. Run one from the Console.</td></tr>';
    }
}

// ---------------------------------------------------------------- run detail

async function loadRunDetail(runId) {
    const res = await fetch(`/api/runs/${runId}`);
    if (!res.ok) {
        showView("viewList");
        return;
    }
    const data = await res.json();
    const run = data.run;
    const s = run.summary || {};

    const detail = $("viewDetail");
    detail.innerHTML = `
        <div class="card">
            <div class="section-header">
                <h3>Run #${run.id} — ${esc(run.endpoint_name)}
                    <span class="badge">${esc(run.model_name)}</span>
                    ${run.workload_name ? `<span class="badge">${esc(run.workload_name)}</span>` : ""}
                </h3>
                <button class="btn-primary" onclick="window.location.hash=''">← All runs</button>
            </div>
            <p class="muted small">Started ${esc((run.started_at || "").slice(0, 19).replace("T", " "))} UTC ·
                ${run.num_requests} requests · concurrency ${run.concurrency}
                ${run.temperature !== null && run.temperature !== undefined ? ` · temp ${run.temperature}` : ""}
                ${run.max_tokens ? ` · max_tokens ${run.max_tokens}` : ""}</p>
            <div class="stat-grid">
                <div class="stat"><div class="label">Success</div><div class="value ${s.success_rate >= 0.99 ? "good" : ""}">${s.success_rate !== undefined ? (s.success_rate * 100).toFixed(1) + "%" : "—"}</div></div>
                <div class="stat"><div class="label">TTFT p50 / p95</div><div class="value">${fmt(s.ttft_ms?.p50, 0)} / ${fmt(s.ttft_ms?.p95, 0)} ms</div></div>
                <div class="stat"><div class="label">Decode p50 / p95</div><div class="value accent">${fmt(s.decode_tps?.p50)} / ${fmt(s.decode_tps?.p95)} tok/s</div></div>
                <div class="stat"><div class="label">Prefill p50</div><div class="value">${fmt(s.prefill_tps?.p50, 0)} tok/s</div></div>
                <div class="stat"><div class="label">ITL p50 / p95</div><div class="value">${fmt(s.inter_token_latency_ms?.p50)} / ${fmt(s.inter_token_latency_ms?.p95)} ms</div></div>
                <div class="stat"><div class="label">Latency p50</div><div class="value">${fmt(s.latency_ms?.p50, 0)} ms</div></div>
                <div class="stat"><div class="label">Throughput</div><div class="value accent">${fmt(s.aggregate_output_tps)} tok/s</div></div>
                <div class="stat"><div class="label">Tokens in/out</div><div class="value">${s.total_input_tokens ?? "—"} / ${s.total_output_tokens ?? "—"}</div></div>
                ${s.slo ? `<div class="stat"><div class="label">Goodput (SLO)</div><div class="value accent">${fmt(s.slo.goodput, 2)} req/s · ${((s.slo.slo_attainment || 0) * 100).toFixed(0)}% attainment</div></div>` : ""}
                ${s.good_request_fraction !== undefined ? `<div class="stat"><div class="label">Good requests</div><div class="value ${s.good_request_fraction >= 0.99 ? "good" : "bad"}">${(s.good_request_fraction * 100).toFixed(0)}%</div></div>` : ""}
                ${s.cost ? `<div class="stat"><div class="label">Est. cost</div><div class="value accent">$${s.cost.estimated_cost_usd.toFixed(4)} <span class="muted small">(${esc(s.cost.matched_model)} via ${esc(s.cost.pricing_source)})</span></div></div>` : ""}
                ${s.hardware ? `<div class="stat"><div class="label">Hardware</div><div class="value">${esc(s.hardware.name)}${s.hardware.vram_gb ? ` · ${s.hardware.vram_gb} GB` : ""}${s.hardware.memory_bandwidth_gbps ? ` · ${s.hardware.memory_bandwidth_gbps} GB/s` : ""}${s.hardware.price_usd ? ` · $${Number(s.hardware.price_usd).toLocaleString()}` : ""}</div></div>` : ""}
            </div>
            ${Object.keys(s.outcomes || {}).length ? `<p class="muted small" style="margin-top:8px">Outcomes: ${Object.entries(s.outcomes).map(([k, v]) => `${esc(k)}: ${v}`).join(" · ")}${s.warmup_requests ? ` · warmup ${s.warmup_requests} excluded` : ""}</p>` : ""}
            ${s.conformance ? `
            <div class="section-header" style="margin-top:16px">
                <h3>Conformance — ${esc(s.conformance.suite)}
                    <span class="badge ${s.conformance.score >= 0.99 ? "good" : s.conformance.score >= 0.5 ? "" : "danger"}">${(s.conformance.score * 100).toFixed(0)}% (${s.conformance.passed}/${s.conformance.total})</span>
                </h3>
            </div>
            <div class="stat-grid">
                ${Object.entries(s.conformance.by_check || {}).map(
                    ([name, c]) => `<div class="stat"><div class="label">✓ ${esc(name)}</div>
                        <div class="value ${c.passed === c.total ? "good" : "bad"}">${c.passed}/${c.total}</div></div>`
                ).join("")}
            </div>` : ""}
        </div>
        <div class="card">
            <h3>Per-request latency</h3>
            <div class="chart-box"><canvas id="latencyChart"></canvas></div>
        </div>
        <div class="card">
            <h3>Per-request throughput & TTFT</h3>
            <div class="chart-box"><canvas id="tpsChart"></canvas></div>
        </div>
        <div class="card">
            <h3>Requests</h3>
            <table>
                <thead><tr><th>#</th><th class="num">TTFT (ms)</th><th class="num">Latency (ms)</th>
                <th class="num">In tok</th><th class="num">Out tok</th><th>Status</th>
                ${ (data.results || []).some((r) => r.conformance_passed !== null && r.conformance_passed !== undefined) ? "<th>Conf.</th>" : ""}
                <th>Error</th></tr></thead>
                <tbody id="reqTable"></tbody>
            </table>
        </div>`;
    showView("viewDetail");

    const results = data.results || [];
    const labels = results.map((r) => r.id);
    const reqTable = $("reqTable");
    results.forEach((r, i) => {
        const tr = document.createElement("tr");
        let confCell = "";
        if (r.conformance_passed !== null && r.conformance_passed !== undefined) {
            let tip = "";
            try {
                const checks = JSON.parse(r.conformance_detail || "[]");
                tip = checks.map((c) => `${c.passed ? "✓" : "✗"} ${c.name}: ${c.detail}`).join("\n");
            } catch { /* detail not parseable */ }
            confCell = `<td><span class="badge ${r.conformance_passed ? "success" : "danger"}" title="${esc(tip)}">${r.conformance_passed ? "pass" : "fail"}</span></td>`;
        }
        tr.innerHTML = `
            <td>${i + 1}</td>
            <td class="num">${fmt(r.ttft_ms, 1)}</td>
            <td class="num">${fmt(r.latency_ms, 1)}</td>
            <td class="num">${r.input_tokens ?? "—"}</td>
            <td class="num">${r.output_tokens ?? "—"}</td>
            <td>${r.outcome ? `<span class="badge ${r.outcome === "success" ? "success" : r.outcome === "truncated" ? "" : "danger"}">${esc(r.outcome)}</span>` : r.success ? '<span class="badge success">ok</span>' : '<span class="badge danger">fail</span>'}</td>
            ${confCell}
            <td class="muted small">${esc(r.error_message || "")}</td>`;
        reqTable.appendChild(tr);
    });

    if (window.Chart) {
        charts.push(new Chart($("latencyChart"), {
            type: "line",
            data: {
                labels,
                datasets: [
                    { label: "TTFT (ms)", data: results.map((r) => r.ttft_ms), borderColor: "#38bdf8", tension: 0.2 },
                    { label: "Latency (ms)", data: results.map((r) => r.latency_ms), borderColor: "#f59e0b", tension: 0.2 },
                ],
            },
            options: { responsive: true, maintainAspectRatio: false },
        }));
        charts.push(new Chart($("tpsChart"), {
            type: "line",
            data: {
                labels,
                datasets: [
                    {
                        label: "Decode tok/s",
                        data: results.map((r) =>
                            r.success && r.output_tokens && r.latency_ms && r.ttft_ms !== null && r.latency_ms > r.ttft_ms
                                ? r.output_tokens / ((r.latency_ms - r.ttft_ms) / 1000)
                                : null
                        ),
                        borderColor: "#22c55e",
                        tension: 0.2,
                        yAxisID: "y",
                    },
                ],
            },
            options: { responsive: true, maintainAspectRatio: false },
        }));
    }
}

// ---------------------------------------------------------------- comparison

async function loadCompare() {
    const res = await fetch("/api/runs?limit=200");
    const data = await res.json();
    const runs = data.runs || [];

    // Latest run per (endpoint, workload)
    const latest = new Map();
    for (const run of runs) {
        const key = `${run.endpoint_name}::${run.workload_name || "custom"}`;
        if (!latest.has(key)) latest.set(key, run);
    }

    const view = $("viewCompare");
    const rows = [...latest.values()].map((run) => {
        const s = run.summary || {};
        return {
            endpoint: run.endpoint_name,
            model: run.model_name,
            workload: run.workload_name || "custom",
            category: run.workload_category,
            success: s.success_rate,
            ttft: s.ttft_ms?.p50,
            decode: s.decode_tps?.p50,
            prefill: s.prefill_tps?.p50,
            throughput: s.aggregate_output_tps,
        };
    });

    view.innerHTML = `
        <div class="card">
            <div class="section-header">
                <h3>Workload comparison — latest run per endpoint × workload</h3>
                <button class="btn-primary" onclick="window.location.hash=''">← All runs</button>
            </div>
            <table>
                <thead><tr><th>Endpoint</th><th>Model</th><th>Workload</th><th>Category</th>
                <th class="num">Success</th><th class="num">TTFT p50 (ms)</th><th class="num">Decode (tok/s)</th>
                <th class="num">Prefill (tok/s)</th><th class="num">Throughput (tok/s)</th></tr></thead>
                <tbody id="compareTable"></tbody>
            </table>
        </div>
        <div class="card">
            <h3>Decode speed by workload</h3>
            <div class="chart-box"><canvas id="compareChart"></canvas></div>
        </div>`;
    showView("viewCompare");

    const tbody = $("compareTable");
    for (const r of rows) {
        const tr = document.createElement("tr");
        tr.innerHTML = `
            <td>${esc(r.endpoint)}</td><td class="muted small">${esc(r.model || "")}</td>
            <td>${esc(r.workload)}</td><td class="muted">${esc(r.category || "—")}</td>
            <td class="num ${r.success >= 0.99 ? "good" : ""}">${r.success !== undefined ? (r.success * 100).toFixed(0) + "%" : "—"}</td>
            <td class="num">${fmt(r.ttft, 0)}</td><td class="num">${fmt(r.decode)}</td>
            <td class="num">${fmt(r.prefill, 0)}</td><td class="num">${fmt(r.throughput)}</td>`;
        tbody.appendChild(tr);
    }

    if (window.Chart && rows.length) {
        charts.push(new Chart($("compareChart"), {
            type: "bar",
            data: {
                labels: rows.map((r) => `${r.endpoint} · ${r.workload}`),
                datasets: [{ label: "Decode tok/s (p50)", data: rows.map((r) => r.decode), backgroundColor: "#22c55e" }],
            },
            options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } } },
        }));
    }
}

function showCompare() {
    window.location.hash = "#/compare";
}

// ---------------------------------------------------------------- routing

function route() {
    const hash = window.location.hash;
    const runMatch = hash.match(/#\/run\/(\d+)/);
    if (runMatch) {
        loadRunDetail(runMatch[1]);
    } else if (hash === "#/compare") {
        loadCompare();
    } else {
        showView("viewList");
        loadRuns();
    }
}

document.addEventListener("DOMContentLoaded", async () => {
    if (window.Chart) {
        Chart.defaults.font.family = "'Inter', 'Segoe UI', Arial, sans-serif";
        Chart.defaults.color = "#94a3b8";
        Chart.defaults.borderColor = "#334155";
    }
    await loadFilters();
    route();
    window.addEventListener("hashchange", route);
});