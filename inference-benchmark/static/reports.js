/* Reports page: generate + list reports. */

const $ = (id) => document.getElementById(id);

const esc = (s) =>
    String(s ?? "").replace(/[&<>"']/g, (c) => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));

function showStatus(message, type = "info") {
    const area = $("statusArea");
    area.textContent = message;
    area.classList.remove("hidden");
    area.style.background =
        type === "success" ? "rgba(34,197,94,.10)" :
        type === "error" ? "rgba(239,68,68,.10)" : "rgba(56,189,248,.10)";
}

async function loadJudgeOptions() {
    const res = await fetch("/api/endpoints");
    const data = await res.json();
    const sel = $("judgeEndpoint");
    for (const ep of data.endpoints || []) {
        const opt = document.createElement("option");
        opt.value = ep.name;
        opt.textContent = `${ep.name} (${ep.model_name})`;
        sel.appendChild(opt);
    }
}

async function loadReports() {
    const res = await fetch("/api/reports");
    const data = await res.json();
    const tbody = $("reportsTable");
    tbody.innerHTML = "";
    for (const r of data.reports || []) {
        const tr = document.createElement("tr");
        tr.innerHTML = `
            <td>${r.id}</td>
            <td>${esc(r.title)}</td>
            <td>${r.window_days}d</td>
            <td class="muted small">${esc((r.created_at || "").slice(0, 19).replace("T", " "))}</td>
            <td><a href="/reports/${r.id}" style="color:var(--accent)">View report →</a></td>`;
        tbody.appendChild(tr);
    }
    if (!(data.reports || []).length) {
        tbody.innerHTML = '<tr><td colspan="5" class="muted">No reports yet — generate one above.</td></tr>';
    }
}

async function generateReport() {
    const btn = $("genBtn");
    btn.disabled = true;
    showStatus("Generating report…", "info");
    try {
        const payload = { window_days: parseInt($("windowDays").value, 10) || 7 };
        if ($("judgeEndpoint").value) payload.judge_endpoint = $("judgeEndpoint").value;
        if ($("reportTitle").value.trim()) payload.title = $("reportTitle").value.trim();

        const res = await fetch("/api/reports/generate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Generation failed");
        showStatus(`Report #${data.report.id} generated`, "success");
        loadReports();
    } catch (err) {
        showStatus(`Report generation failed: ${err.message}`, "error");
    } finally {
        btn.disabled = false;
    }
}

document.addEventListener("DOMContentLoaded", () => {
    loadJudgeOptions();
    loadReports();
});