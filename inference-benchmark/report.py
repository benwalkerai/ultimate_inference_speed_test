"""Report generation: deterministic stats aggregation + optional LLM judge.

A report answers "which endpoint/model performed best, for what kind of
work, on this hardware?" over a time window:

1. **Deterministic layer** — aggregates stored :class:`BenchmarkRun`
    summaries per endpoint and workload, then picks leaders:
    fastest decode, lowest TTFT, most reliable, best for code, highest
    aggregate throughput, best goodput under SLO (when SLOs were configured).
2. **LLM judge layer (optional)** — sends a fixed probe prompt to every
    tested endpoint, collects sample outputs, and asks a configured judge
    endpoint to rate them. This is a **qualitative spot-check**, NOT an
    intelligence ranking: single-sample judge scores are not a recognised
    basis for "most intelligent" claims (judge-human agreement reflects
    surface preferences; position/verbosity biases are documented). Skipped
    gracefully when no judge is configured or the call fails.

The rendered report is a self-contained HTML page (inline CSS + Chart.js
from CDN) stored in the database and viewable at ``/reports/<id>``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Any

from benchmark import chat_once
from models import BenchmarkRun, Endpoint, Report
from workloads import JUDGE_PROBE_PROMPT

# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------


def collect_stats(window_days: int = 7) -> dict[str, Any]:
    """Aggregate benchmark runs within the window, grouped by endpoint."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=window_days)

    runs = (
        BenchmarkRun.query.join(Endpoint, BenchmarkRun.endpoint_id == Endpoint.id)  # type: ignore[arg-type]
        .filter(BenchmarkRun.started_at >= cutoff)
        .order_by(BenchmarkRun.started_at.desc())  # type: ignore[attr-defined]
        .all()
    )

    endpoints: dict[str, dict[str, Any]] = {}
    for run in runs:
        ep = run.endpoint
        ep_name = ep.name if ep else f"endpoint-{run.endpoint_id}"
        entry = endpoints.setdefault(
            ep_name,
            {
                "model": ep.model_name if ep else "?",
                "url": ep.url if ep else "?",
                "runs": 0,
                "failed_runs": 0,
                "workloads": {},
            },
        )
        entry["runs"] += 1

        summary = run.summary or {}
        if summary.get("error"):
            entry["failed_runs"] += 1
            continue

        workload_name = (
            run.workload.name
            if run.workload
            else (summary.get("workload") or summary.get("suite") or "custom")
        )
        # Runs are newest-first, so the first entry per workload is the latest.
        if workload_name not in entry["workloads"]:
            conformance = summary.get("conformance")
            entry["workloads"][workload_name] = {
                "category": run.workload.category if run.workload else None,
                "success_rate": summary.get("success_rate"),
                "ttft_p50": (summary.get("ttft_ms") or {}).get("p50"),
                "decode_p50": (summary.get("decode_tps") or {}).get("p50"),
                "prefill_p50": (summary.get("prefill_tps") or {}).get("p50"),
                "aggregate_tps": summary.get("aggregate_output_tps"),
                "requests": summary.get("num_requests"),
                "run_id": run.id,
                "conformance": conformance,
                "conf_score": (conformance or {}).get("score"),
                "goodput": (summary.get("slo") or {}).get("goodput"),
                "good_request_fraction": summary.get("good_request_fraction"),
                "outcomes": summary.get("outcomes"),
                "cost": summary.get("cost"),
            }

    return {
        "window_days": window_days,
        "period_start": cutoff.isoformat(),
        "period_end": now.isoformat(),
        "generated_at": now.isoformat(),
        "total_runs": len(runs),
        "endpoints": endpoints,
    }


def _iter_pairs(stats: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for ep_name, data in stats["endpoints"].items():
        for wl_name, metrics in data["workloads"].items():
            yield {"endpoint": ep_name, "workload": wl_name, **metrics}


def compute_leaders(stats: dict[str, Any]) -> dict[str, Any]:
    """Pick deterministic leaders across all (endpoint, workload) pairs."""
    pairs = list(_iter_pairs(stats))
    leaders: dict[str, Any] = {}

    def pick(
        candidates: list[dict[str, Any]], key: str, reverse: bool = True
    ) -> dict[str, Any] | None:
        usable = [p for p in candidates if p.get(key) is not None]
        if not usable:
            return None
        return max(usable, key=lambda p: p[key]) if reverse else min(usable, key=lambda p: p[key])

    leaders["fastest_decode"] = pick(pairs, "decode_p50")
    leaders["lowest_ttft"] = pick(
        [p for p in pairs if p.get("ttft_p50") is not None], "ttft_p50", reverse=False
    )
    leaders["most_reliable"] = pick(pairs, "success_rate")

    code_pairs = [p for p in pairs if p.get("category") == "code" and (p.get("decode_p50") or 0) > 0]
    leaders["best_for_code"] = (
        max(code_pairs, key=lambda p: p["decode_p50"] * (p.get("success_rate") or 0), default=None)
        if code_pairs
        else None
    )
    leaders["highest_throughput"] = pick(pairs, "aggregate_tps")

    conf_pairs = [p for p in pairs if p.get("conf_score") is not None]
    leaders["best_conformance"] = (
        max(conf_pairs, key=lambda p: (p["conf_score"], p.get("success_rate") or 0), default=None)
        if conf_pairs
        else None
    )

    goodput_pairs = [p for p in pairs if p.get("goodput") is not None]
    leaders["best_goodput"] = (
        max(goodput_pairs, key=lambda p: (p["goodput"], p.get("success_rate") or 0), default=None)
        if goodput_pairs
        else None
    )

    return leaders


# ---------------------------------------------------------------------------
# LLM judge (optional)
# ---------------------------------------------------------------------------

_JUDGE_INSTRUCTIONS = (
    "You are an evaluator comparing AI model writing quality. Below are responses "
    "to the same creative prompt from different models. For EACH response, rate it "
    "1-10 on technical accuracy, clarity, and charm. Respond with ONLY a JSON "
    'object of the form: {"ratings": {"<name>": {"score": <number>, '
    '"rationale": "<one sentence>"}}}. No other text.'
)


def _extract_json(raw: str) -> dict | None:
    """Pull the first JSON object out of an LLM response (fences tolerated)."""
    text = re.sub(r"```(?:json)?", "", raw).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def judge_quality(
    stats: dict[str, Any],
    judge_endpoint: Endpoint | None,
    timeout: float = 120.0,
) -> dict[str, Any] | None:
    """Probe every tested endpoint and ask the judge endpoint to rank them.

    Returns None when no judge is configured; a dict with an ``error`` key
    when sampling or judging fails.
    """
    if judge_endpoint is None:
        return None

    samples: dict[str, str] = {}
    for ep_name in stats["endpoints"]:
        ep = Endpoint.query.filter_by(name=ep_name).first()
        if ep is None:
            continue
        text = chat_once(ep.url, ep.model_name, JUDGE_PROBE_PROMPT, timeout=timeout)
        if text:
            samples[ep_name] = text[:1500]

    if len(samples) < 2:
        return {
            "error": f"need at least 2 sample responses to compare (got {len(samples)})",
            "samples": samples,
        }

    listing = "\n\n".join(
        f"=== Response from {name} ===\n{text}" for name, text in samples.items()
    )
    raw = chat_once(
        judge_endpoint.url,
        judge_endpoint.model_name,
        f"{_JUDGE_INSTRUCTIONS}\n\n{listing}",
        timeout=timeout,
    )
    if raw is None:
        return {"error": "judge endpoint call failed", "samples": samples}

    parsed = _extract_json(raw)
    ratings = (parsed or {}).get("ratings")
    if not isinstance(ratings, dict) or not ratings:
        return {"error": "judge response was not parseable JSON", "raw": raw[:500], "samples": samples}

    rankings = []
    for name, rating in ratings.items():
        if isinstance(rating, dict):
            rankings.append(
                {
                    "endpoint": name,
                    "score": rating.get("score"),
                    "rationale": rating.get("rationale"),
                }
            )
    rankings.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0)))

    return {
        "judge_model": f"{judge_endpoint.name} ({judge_endpoint.model_name})",
        "probe_prompt": JUDGE_PROBE_PROMPT,
        "rankings": rankings,
        "samples": samples,
    }


# ---------------------------------------------------------------------------
# HTML rendering
# ---------------------------------------------------------------------------

_CSS = """
:root { --bg:#0f172a; --card:#1e293b; --text:#f8fafc; --muted:#94a3b8;
        --accent:#38bdf8; --good:#22c55e; --border:#334155; }
* { box-sizing:border-box; margin:0; padding:0; }
body { background:var(--bg); color:var(--text);
       font-family:Inter,'Segoe UI',Arial,sans-serif; padding:32px; }
.wrap { max-width:1100px; margin:0 auto; }
h1 { font-size:28px; margin-bottom:4px; }
h2 { font-size:20px; margin:28px 0 12px; }
.meta { color:var(--muted); margin-bottom:24px; font-size:14px; }
.card { background:var(--card); border:1px solid var(--border); border-radius:12px;
        padding:20px; margin-bottom:20px; }
.leaders { display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:14px; }
.leader { background:var(--card); border:1px solid var(--border); border-radius:12px; padding:16px; }
.leader .label { color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.05em; }
.leader .value { font-size:20px; font-weight:700; margin:6px 0 2px; color:var(--accent); }
.leader .sub { color:var(--muted); font-size:13px; }
table { width:100%; border-collapse:collapse; font-size:14px; }
th,td { text-align:left; padding:8px 10px; border-bottom:1px solid var(--border); }
th { color:var(--muted); font-weight:600; font-size:12px; text-transform:uppercase; }
td.num, th.num { text-align:right; font-variant-numeric:tabular-nums; }
.good { color:var(--good); } .bad { color:#ef4444; } .muted { color:var(--muted); }
.chart-box { height:320px; position:relative; }
footer { color:var(--muted); font-size:12px; margin-top:32px; border-top:1px solid var(--border); padding-top:16px; }
"""


def _fmt(value: Any, suffix: str = "", digits: int = 1) -> str:
    if value is None:
        return "—"
    if isinstance(value, (int, float)):
        return f"{value:.{digits}f}{suffix}"
    return str(value)


def _leader_card(label: str, pair: dict | None, value_key: str, suffix: str = "", pct: bool = False) -> str:
    if not pair:
        return (
            f'<div class="leader"><div class="label">{label}</div>'
            f'<div class="value muted">no data</div></div>'
        )
    value = pair.get(value_key)
    value_html = f"{value * 100:.0f}%" if value is not None and pct else _fmt(value, suffix)
    return (
        f'<div class="leader"><div class="label">{label}</div>'
        f'<div class="value">{value_html}</div>'
        f'<div class="sub">{pair["endpoint"]} · {pair["workload"]}</div></div>'
    )


def render_report_html(
    title: str,
    stats: dict[str, Any],
    leaders: dict[str, Any],
    judge: dict[str, Any] | None,
) -> str:
    """Render a self-contained HTML report page."""
    leader_cards = "".join(
        [
            _leader_card("Fastest decode", leaders.get("fastest_decode"), "decode_p50", " tok/s"),
            _leader_card("Lowest TTFT", leaders.get("lowest_ttft"), "ttft_p50", " ms"),
            _leader_card("Most reliable", leaders.get("most_reliable"), "success_rate", ""),
            _leader_card("Best for code", leaders.get("best_for_code"), "decode_p50", " tok/s"),
            _leader_card("Highest throughput", leaders.get("highest_throughput"), "aggregate_tps", " tok/s"),
            _leader_card("Best conformance", leaders.get("best_conformance"), "conf_score", pct=True),
            _leader_card("Best goodput (SLO)", leaders.get("best_goodput"), "goodput", " req/s"),
        ]
    )

    # Per-endpoint / per-workload table
    rows = []
    for ep_name, data in sorted(stats["endpoints"].items()):
        for wl_name, m in sorted(data["workloads"].items()):
            success = m.get("success_rate")
            success_cls = "good" if (success or 0) >= 0.99 else ("bad" if (success or 0) < 0.5 else "")
            rows.append(
                f"<tr><td>{ep_name}</td><td>{data['model']}</td><td>{wl_name}</td>"
                f"<td class='muted'>{m.get('category') or '—'}</td>"
                f"<td class='num {success_cls}'>{_fmt(success, '', 2) if success is not None else '—'}</td>"
                f"<td class='num'>{_fmt(m.get('ttft_p50'), '', 0)}</td>"
                f"<td class='num'>{_fmt(m.get('decode_p50'))}</td>"
                f"<td class='num'>{_fmt(m.get('prefill_p50'), '', 0)}</td>"
                f"<td class='num'>{_fmt(m.get('aggregate_tps'))}</td>"
                f"<td class='num'>{_fmt(m.get('goodput'), '', 2) if m.get('goodput') is not None else '—'}</td>"
                f"<td class='num'>{('$' + format(m['cost']['estimated_cost_usd'], '.4f')) if m.get('cost') else '—'}</td>"
                f"<td class='num'>{m.get('requests') or '—'}</td></tr>"
            )
    table_html = (
        "<table><thead><tr><th>Endpoint</th><th>Model</th><th>Workload</th><th>Category</th>"
        "<th class='num'>Success</th><th class='num'>TTFT p50 (ms)</th><th class='num'>Decode (tok/s)</th>"
        "<th class='num'>Prefill (tok/s)</th><th class='num'>Aggregate (tok/s)</th>"
        "<th class='num'>Goodput (req/s)</th><th class='num'>Est. cost</th><th class='num'>Reqs</th>"
        "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
        if rows
        else "<p class='muted'>No benchmark runs in this window.</p>"
    )

    # Judge section (qualitative spot-check, not an intelligence ranking)
    if judge is None:
        judge_html = (
            "<p class='muted'>No LLM judge configured — quality spot-check skipped. "
            "Generate with <code>--judge-endpoint &lt;name&gt;</code> to enable it.</p>"
        )
    elif judge.get("error"):
        judge_html = f"<p class='bad'>Judge unavailable: {judge['error']}</p>"
    else:
        rank_rows = "".join(
            f"<tr><td>{i + 1}</td><td>{r['endpoint']}</td>"
            f"<td class='num good'>{_fmt(r.get('score'), '', 1)}</td>"
            f"<td class='muted'>{r.get('rationale') or ''}</td></tr>"
            for i, r in enumerate(judge.get("rankings", []))
        )
        judge_html = (
            f"<p class='muted'>Judge: {judge.get('judge_model')} · probe: shared creative-writing prompt</p>"
            f"<table><thead><tr><th>#</th><th>Endpoint</th><th class='num'>Score</th><th>Rationale</th></tr>"
            f"</thead><tbody>{rank_rows}</tbody></table>"
        )

    chart_data = json.dumps(
        {
            "labels": [f"{ep} · {wl}" for ep, d in stats["endpoints"].items() for wl in d["workloads"]],
            "decode": [
                d["workloads"][wl].get("decode_p50")
                for d in stats["endpoints"].values()
                for wl in d["workloads"]
            ],
            "ttft": [
                d["workloads"][wl].get("ttft_p50")
                for d in stats["endpoints"].values()
                for wl in d["workloads"]
            ],
        }
    )

    generated_str = stats["generated_at"][:19].replace("T", " ")
    window_days = stats["window_days"]
    total_runs = stats["total_runs"]

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
<style>{_CSS}</style>
</head>
<body>
<div class="wrap">
<h1>{title}</h1>
<p class="meta">Window: last {window_days} days · {total_runs} benchmark runs ·
generated {generated_str} UTC</p>

<h2>Leaders</h2>
<div class="leaders">{leader_cards}</div>

<h2>All results</h2>
<div class="card">{table_html}</div>

<h2>Performance charts</h2>
<div class="card"><div class="chart-box"><canvas id="decodeChart"></canvas></div></div>
<div class="card"><div class="chart-box"><canvas id="ttftChart"></canvas></div></div>

<h2>Quality spot-check (LLM judge)</h2>
<div class="card"><p class="muted small" style="margin-top:0">Qualitative single-sample comparison —
<strong>not</strong> an intelligence ranking. Judge scores carry position/verbosity biases and should not be
published as "best model" claims; for defensible quality claims use verifiable benchmarks (code/JSON conformance
suites above) or multi-sample arenas.</p>{judge_html}</div>

<footer>
Generated deterministically from stored benchmark runs. Decode rate = output tokens /
(time to last token − TTFT); prefill rate = input tokens / TTFT; aggregate throughput =
total output tokens / wall time; goodput = requests per second meeting the configured
TTFT/ITL SLOs. TTFT includes network round trip. Judge scores are one-sample LLM
evaluations — qualitative spot-checks only.
</footer>
</div>
<script>
const DATA = {chart_data};
Chart.defaults.color = '#94a3b8';
Chart.defaults.borderColor = '#334155';
function barChart(id, label, values, color) {{
  new Chart(document.getElementById(id), {{
    type: 'bar',
    data: {{ labels: DATA.labels, datasets: [{{ label: label, data: values, backgroundColor: color }}] }},
    options: {{ responsive: true, maintainAspectRatio: false,
                plugins: {{ legend: {{ display: false }} }} }}
  }});
}}
barChart('decodeChart', 'Decode tok/s (p50)', DATA.decode, '#22c55e');
barChart('ttftChart', 'TTFT ms (p50)', DATA.ttft, '#38bdf8');
</script>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def generate_report(
    window_days: int = 7,
    judge_endpoint_name: str | None = None,
    title: str | None = None,
    save: bool = True,
) -> Report:
    """Build a report end to end and (optionally) persist it.

    Args:
        window_days: How far back to aggregate runs.
        judge_endpoint_name: Name of a configured endpoint to use as the LLM
            judge for the intelligence ranking (optional).
        title: Report title; defaults to a dated weekly title.
        save: Persist the Report row to the database.

    Returns:
        The created (and saved) Report instance.
    """
    stats = collect_stats(window_days)
    leaders = compute_leaders(stats)

    judge: dict[str, Any] | None = None
    judge_endpoint: Endpoint | None = None
    if judge_endpoint_name:
        judge_endpoint = Endpoint.query.filter_by(name=judge_endpoint_name).first()
        if judge_endpoint is None:
            judge = {"error": f"judge endpoint '{judge_endpoint_name}' not found"}
        else:
            judge = judge_quality(stats, judge_endpoint)

    if title is None:
        title = f"Inference Performance Report — {stats['period_end'][:10]}"

    html = render_report_html(title, stats, leaders, judge)

    report = Report(
        title=title,
        window_days=window_days,
        period_start=datetime.fromisoformat(stats["period_start"]),
        period_end=datetime.fromisoformat(stats["period_end"]),
        summary={
            "total_runs": stats["total_runs"],
            "endpoints": {
                name: {"runs": d["runs"], "workloads": sorted(d["workloads"])}
                for name, d in stats["endpoints"].items()
            },
            "leaders": leaders,
            "judge": (
                {"rankings": judge.get("rankings"), "judge_model": judge.get("judge_model")}
                if judge and not judge.get("error")
                else {"error": (judge or {}).get("error")}
            ),
        },
        html=html,
    )

    if save:
        from database import db

        db.session.add(report)
        db.session.commit()

    return report
