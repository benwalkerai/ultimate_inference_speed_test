/* Console page: workloads, endpoints, benchmark runs. */

const $ = (id) => document.getElementById(id);

const fmt = (v, digits = 1, suffix = "") =>
    v === null || v === undefined ? "—" : `${Number(v).toFixed(digits)}${suffix}`;

const esc = (s) =>
    String(s ?? "").replace(/[&<>"']/g, (c) => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));

// ---------------------------------------------------------------- workloads

let workloads = [];

async function loadWorkloads() {
    const res = await fetch("/api/workloads");
    const data = await res.json();
    workloads = data.workloads || [];

    const select = $("workloadSelect");
    select.innerHTML = "";

    const custom = document.createElement("option");
    custom.value = "__custom__";
    custom.textContent = "Custom prompt…";
    select.appendChild(custom);

    const byCategory = {};
    for (const w of workloads) {
        (byCategory[w.category] ||= []).push(w);
    }
    for (const [category, items] of Object.entries(byCategory)) {
        const group = document.createElement("optgroup");
        group.label = category;
        for (const w of items) {
            const opt = document.createElement("option");
            opt.value = w.name;
            const tokens = w.expected_output_tokens ? ` ~${w.expected_output_tokens} tok out` : "";
            opt.textContent = `${w.name}${tokens}`;
            group.appendChild(opt);
        }
        select.appendChild(group);
    }
    select.value = workloads.length ? workloads[0].name : "__custom__";
    updateWorkloadInfo();
    select.onchange = updateWorkloadInfo;
}

function updateWorkloadInfo() {
    const name = $("workloadSelect").value;
    const w = workloads.find((x) => x.name === name);
    const desc = $("workloadDesc");
    const customGroup = $("customPromptGroup");
    if (w) {
        desc.textContent = `${w.description || ""}${w.expected_output_tokens ? ` · expected ~${w.expected_output_tokens} output tokens` : ""}`;
        customGroup.classList.add("hidden");
    } else {
        desc.textContent = "Write your own prompt below.";
        customGroup.classList.remove("hidden");
    }
}

// ---------------------------------------------------------------- suites

let suites = [];

async function loadSuites() {
    const res = await fetch("/api/conformance/suites");
    const data = await res.json();
    suites = data.suites || [];

    const select = $("suiteSelect");
    // Keep the "None" option; append suite options.
    for (const s of suites) {
        const opt = document.createElement("option");
        opt.value = s.name;
        opt.textContent = `${s.name}${s.uses_tools ? " (tools)" : ""}`;
        select.appendChild(opt);
    }
    select.onchange = updateSuiteInfo;
    updateSuiteInfo();
}

function updateSuiteInfo() {
    const name = $("suiteSelect").value;
    const s = suites.find((x) => x.name === name);
    const desc = $("suiteDesc");
    if (s) {
        desc.textContent = `${s.description} Checks: ${s.checks.join(", ")}.`;
    } else {
        desc.textContent = "";
    }
}

// ---------------------------------------------------------------- endpoints

async function refreshEndpoints() {
    const res = await fetch("/api/endpoints");
    const data = await res.json();
    const tbody = $("endpointTable");
    tbody.innerHTML = "";
    for (const ep of data.endpoints || []) {
        const tr = document.createElement("tr");
        const hw = ep.hardware_profile ? esc(ep.hardware_profile.name) : "—";
        const prov = ep.provider === "anthropic" ? '<span class="badge">anthropic</span>' : "openai";
        tr.innerHTML = `
            <td><input type="checkbox" class="ep-check" value="${esc(ep.name)}" checked ${ep.is_active ? "" : "disabled"}></td>
            <td>${esc(ep.name)} ${ep.is_active ? "" : '<span class="badge danger">inactive</span>'}</td>
            <td class="muted small">${esc(ep.url)}</td>
            <td>${esc(ep.model_name)}</td>
            <td class="small">${prov}${ep.has_api_key ? " 🔑" : ""}</td>
            <td class="muted small">${hw}</td>`;
        tbody.appendChild(tr);
    }
    if (!(data.endpoints || []).length) {
        tbody.innerHTML = '<tr><td colspan="6" class="muted">No endpoints yet — add one below.</td></tr>';
    }
}

async function addEndpoint() {
    const name = $("newName").value.trim();
    const url = $("newUrl").value.trim();
    const model = $("newModel").value.trim();
    if (!name || !url || !model) {
        showStatus("Name, URL and model are all required", "error");
        return;
    }
    const payload = { name, url, model_name: model };
    const provider = $("newProvider").value;
    if (provider && provider !== "openai") payload.provider = provider;
    const apiKey = $("newApiKey").value.trim();
    if (apiKey) payload.api_key = apiKey;
    const hardwareId = $("newHardware").value;
    if (hardwareId) payload.hardware_profile_id = parseInt(hardwareId, 10);
    const res = await fetch("/api/endpoints", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
    });
    if (res.ok) {
        $("newName").value = ""; $("newUrl").value = ""; $("newModel").value = ""; $("newApiKey").value = "";
        showStatus(`Endpoint '${name}' saved`, "success");
        refreshEndpoints();
    } else {
        const data = await res.json().catch(() => ({}));
        showStatus(data.error || "Failed to add endpoint", "error");
    }
}

async function loadHardwareOptions() {
    const select = $("newHardware");
    if (!select) return;
    try {
        const res = await fetch("/api/hardware");
        const data = await res.json();
        for (const h of data.hardware || []) {
            const opt = document.createElement("option");
            opt.value = h.id;
            opt.textContent = `${h.name}${h.price_usd ? ` ($${h.price_usd}/unit)` : ""}`;
            select.appendChild(opt);
        }
    } catch {
        /* hardware list is optional */
    }
}

// ---------------------------------------------------------------- run

function showStatus(message, type = "info") {
    const area = $("statusArea");
    area.textContent = message;
    area.classList.remove("hidden");
    area.style.background =
        type === "success" ? "rgba(34,197,94,.10)" :
        type === "error" ? "rgba(239,68,68,.10)" : "rgba(56,189,248,.10)";
    if (type !== "info") setTimeout(() => area.classList.add("hidden"), 4000);
}

async function runBenchmark() {
    const workloadName = $("workloadSelect").value;
    const suiteName = $("suiteSelect").value;
    const payload = {
        num_requests: parseInt($("numRequests").value, 10) || 10,
        concurrency: parseInt($("concurrency").value, 10) || 5,
        endpoints: [...document.querySelectorAll(".ep-check:checked")].map((c) => ({ name: c.value })),
    };
    if (suiteName) {
        // A suite carries its own prompt (and tools); workload/prompt are ignored.
        payload.suite = suiteName;
    } else if (workloadName !== "__custom__") {
        payload.workload = workloadName;
    } else {
        payload.prompt = $("promptBox").value;
    }

    const temp = $("temperature").value;
    const maxTok = $("maxTokens").value;
    if (temp !== "") payload.temperature = parseFloat(temp);
    if (maxTok !== "") payload.max_tokens = parseInt(maxTok, 10);

    const warmup = $("warmup").value;
    if (warmup !== "") payload.warmup = parseInt(warmup, 10);
    const sloTtft = $("sloTtft").value;
    const sloItl = $("sloItl").value;
    if (sloTtft !== "") payload.slo_ttft_ms = parseFloat(sloTtft);
    if (sloItl !== "") payload.slo_itl_ms = parseFloat(sloItl);

    if (!payload.endpoints.length) {
        showStatus("Select at least one endpoint", "error");
        return;
    }

    const btn = $("runBtn");
    btn.disabled = true;
    showStatus("Running benchmark… (this blocks until all requests complete)", "info");

    try {
        const res = await fetch("/api/run-benchmark", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Benchmark failed");
        showStatus("Benchmark complete", "success");
        renderSummaries(data.summaries || [], data.run_ids || []);
    } catch (err) {
        showStatus(`Benchmark failed: ${err.message}`, "error");
    } finally {
        btn.disabled = false;
    }
}

function stat(label, value, cls = "") {
    return `<div class="stat"><div class="label">${label}</div><div class="value ${cls}">${value}</div></div>`;
}

function outcomeSummary(s) {
    const outcomes = s.outcomes || {};
    const parts = Object.entries(outcomes).map(([k, v]) => `${k}: ${v}`);
    return parts.length ? parts.join(" · ") : "";
}

// ---------------------------------------------------------------- sweep

async function runSweep() {
    const workloadName = $("workloadSelect").value;
    const suiteName = $("suiteSelect").value;
    const levelsRaw = $("sweepLevels").value.trim();
    const levels = levelsRaw
        ? levelsRaw.split(",").map((l) => parseInt(l.trim(), 10)).filter((l) => Number.isFinite(l))
        : [1, 2, 4, 8];

    const endpointNames = [...document.querySelectorAll(".ep-check:checked")].map((c) => c.value);
    if (!endpointNames.length) {
        showStatus("Select at least one endpoint", "error");
        return;
    }

    const payload = {
        endpoint_name: endpointNames[0],
        num_requests: parseInt($("numRequests").value, 10) || 10,
        levels,
    };
    if (suiteName) payload.suite = suiteName;
    else if (workloadName !== "__custom__") payload.workload = workloadName;
    else payload.prompt = $("promptBox").value;

    const warmup = $("warmup").value;
    if (warmup !== "") payload.warmup = parseInt(warmup, 10);
    const sloTtft = $("sloTtft").value;
    const sloItl = $("sloItl").value;
    if (sloTtft !== "") payload.slo_ttft_ms = parseFloat(sloTtft);
    if (sloItl !== "") payload.slo_itl_ms = parseFloat(sloItl);

    const btn = $("sweepBtn");
    btn.disabled = true;
    showStatus(`Sweeping ${levels.length} concurrency levels… (this runs ${levels.length} full benchmarks)`, "info");

    try {
        const res = await fetch("/api/run-sweep", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Sweep failed");
        showStatus("Sweep complete", "success");
        renderSweep(data);
    } catch (err) {
        showStatus(`Sweep failed: ${err.message}`, "error");
    } finally {
        btn.disabled = false;
    }
}

function renderSweep(data) {
    const container = $("resultsContainer");
    const sat = data.saturation || {};
    let banner;
    if (sat.still_scaling === null || sat.still_scaling === undefined) {
        banner = `<p class="muted">Not enough levels to analyse saturation.</p>`;
    } else if (sat.still_scaling) {
        banner = `<p class="badge">Still scaling at the highest level tested — raise the ceiling to find saturation.</p>`;
    } else {
        banner = `<p class="badge good">Saturation detected at concurrency ${sat.saturation_concurrency ?? "—"} (gains below ${(sat.gain_threshold * 100).toFixed(0)}% per level).</p>`;
    }
    if (data.best_goodput_concurrency !== null && data.best_goodput_concurrency !== undefined) {
        banner += `<p class="badge">Best goodput under SLO at concurrency ${data.best_goodput_concurrency}.</p>`;
    }

    const rows = (data.levels || [])
        .map((l) => {
            const s = l.summary || {};
            const slo = s.slo || {};
            const isSat = sat.saturation_concurrency === l.concurrency;
            return `<tr${isSat ? ' class="highlight-row"' : ""}>
                <td class="num">${l.concurrency}${isSat ? " ★" : ""}</td>
                <td class="num">${fmt(s.aggregate_output_tps, 1, " tok/s")}</td>
                <td class="num">${slo.goodput !== null && slo.goodput !== undefined ? fmt(slo.goodput, 2, " req/s") : "—"}</td>
                <td class="num">${fmt(s.ttft_ms?.p50, 0, " ms")} / ${fmt(s.ttft_ms?.p95, 0, " ms")} ms</td>
                <td class="num">${fmt(s.decode_tps?.p50, 1, " tok/s")}</td>
                <td class="num ${s.success_rate >= 0.99 ? "good" : "bad"}">${((s.success_rate || 0) * 100).toFixed(0)}%</td>
                <td class="muted small">${esc(outcomeSummary(s))}</td>
                <td><a href="/results#/run/${l.run_id}" style="color:var(--accent)">run #${l.run_id} →</a></td>
            </tr>`;
        })
        .join("");

    container.innerHTML = `
        <div class="card result-card">
            <div class="section-header"><h3>Concurrency sweep — ${esc(data.endpoint)}</h3></div>
            ${banner}
            <table>
                <thead><tr><th class="num">Concurrency</th><th class="num">Aggregate</th>
                <th class="num">Goodput</th><th class="num">TTFT p50/p95</th><th class="num">Decode p50</th>
                <th class="num">Success</th><th>Outcomes</th><th></th></tr></thead>
                <tbody>${rows}</tbody>
            </table>
        </div>`;
}

function renderSummaries(summaries, runIds) {
    const container = $("resultsContainer");
    container.innerHTML = "";
    summaries.forEach((s, i) => {
        const runId = runIds[i];
        if (s.error) {
            container.innerHTML += `<div class="card"><h3>${esc(s.endpoint_name)}</h3>
                <p class="bad" style="color:var(--danger)">${esc(s.error)}</p></div>`;
            return;
        }
        const successPct = ((s.success_rate || 0) * 100).toFixed(1);
        const conf = s.conformance;
        const confBadge = conf
            ? `<span class="badge ${conf.score >= 0.99 ? "good" : conf.score >= 0.5 ? "" : "danger"}">conformance ${conf.score >= 0 ? (conf.score * 100).toFixed(0) : "—"}%</span>`
            : "";
        const confRow = conf
            ? `<div class="stat-grid" style="margin-top:8px">
                ${Object.entries(conf.by_check || {}).map(
                    ([name, c]) =>
                        stat(`✓ ${esc(name)}`, `${c.passed}/${c.total}`, c.passed === c.total ? "good" : "bad")
                ).join("")}
              </div>`
            : "";
        container.innerHTML += `
        <div class="card result-card">
            <div class="section-header">
                <h3>${esc(s.endpoint_name)} <span class="badge">${esc(s.model_name)}</span>
                    ${s.workload ? `<span class="badge">${esc(s.workload)}</span>` : ""}
                    ${confBadge}</h3>
            </div>
            <div class="stat-grid">
                ${stat("Success", `${successPct}%`, successPct >= 99 ? "good" : "")}
                ${stat("TTFT p50", fmt(s.ttft_ms?.p50, 0, " ms"))}
                ${stat("TTFT p95", fmt(s.ttft_ms?.p95, 0, " ms"))}
                ${stat("Decode", fmt(s.decode_tps?.p50, 1, " tok/s"), "accent")}
                ${stat("Prefill", fmt(s.prefill_tps?.p50, 0, " tok/s"))}
                ${stat("Throughput", fmt(s.aggregate_output_tps, 1, " tok/s"), "accent")}
                ${stat("ITL p50", fmt(s.inter_token_latency_ms?.p50, 1, " ms"))}
                ${stat("Latency p50", fmt(s.latency_ms?.p50, 0, " ms"))}
                ${stat("Output tokens", s.total_output_tokens ?? "—")}
                ${stat("Requests", `${s.successful_requests}/${s.num_requests}`)}
                ${s.slo ? stat("Goodput (SLO)", fmt(s.slo.goodput, 2, " req/s"), "accent") : ""}
                ${s.slo ? stat("SLO attainment", `${((s.slo.slo_attainment || 0) * 100).toFixed(0)}%`, (s.slo.slo_attainment || 0) >= 0.95 ? "good" : "bad") : ""}
                ${s.cost ? stat("Est. cost", `$${s.cost.estimated_cost_usd.toFixed(4)}`, "accent") : ""}
            </div>
            ${confRow}
            ${outcomeSummary(s) ? `<p class="muted small" style="margin-top:8px">Outcomes: ${esc(outcomeSummary(s))} · good requests ${((s.good_request_fraction || 0) * 100).toFixed(0)}%${s.warmup_requests ? ` · warmup ${s.warmup_requests}` : ""}</p>` : ""}
            <p class="muted small" style="margin-top:12px">
                Wall time ${fmt(s.wall_time_s, 1, " s")} · concurrency ${s.concurrency}
                ${runId ? ` · <a href="/results#/run/${runId}" style="color:var(--accent)">full run details →</a>` : ""}
            </p>
        </div>`;
    });
}

// ---------------------------------------------------------------- pricing

async function loadPricingStatus() {
    const banner = $("pricingBanner");
    if (!banner) return;
    try {
        const res = await fetch("/api/pricing");
        const p = await res.json();
        if (p.models > 0 && !p.stale) {
            banner.classList.add("hidden");
            return;
        }
        const reason = p.models === 0 ? "no pricing table yet" : "pricing data is stale";
        banner.classList.remove("hidden");
        banner.innerHTML = `
            <div class="card" style="display:flex;align-items:center;gap:12px;padding:10px 16px">
                <span class="muted small">Model pricing: ${reason} — runs will show no cost estimates until refreshed.</span>
                <button id="pricingRefreshBtn" class="btn-primary" style="margin-left:auto" onclick="refreshPricing()">Refresh prices</button>
            </div>`;
    } catch {
        /* pricing is informational — never block the console */
    }
}

async function refreshPricing() {
    const btn = $("pricingRefreshBtn");
    if (btn) {
        btn.disabled = true;
        btn.textContent = "Fetching…";
    }
    try {
        const res = await fetch("/api/pricing/refresh", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({}),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "refresh failed");
        showStatus(`Pricing table rebuilt: ${data.stored} models from ${data.source}`, "success");
    } catch (err) {
        showStatus(`Pricing refresh failed: ${err.message}`, "error");
    }
    await loadPricingStatus();
}

document.addEventListener("DOMContentLoaded", () => {
    loadWorkloads();
    loadSuites();
    refreshEndpoints();
    loadHardwareOptions();
    loadPricingStatus();
    if (window.Chart) {
        Chart.defaults.font.family = "'Inter', 'Segoe UI', Arial, sans-serif";
        Chart.defaults.color = "#94a3b8";
        Chart.defaults.borderColor = "#334155";
    }
});