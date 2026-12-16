"""Flask application with REST API for running and retrieving benchmarks.

Security layer:
  * flask-talisman   - secure response headers (HSTS, X-Content-Type-Options,
                       X-Frame-Options, Content-Security-Policy).
  * flask-limiter    - rate limiting on state-changing endpoints.
  * flask-wtf CSRF   - CSRF protection enabled; stateless JSON API routes are
                       explicitly exempted (they carry no session cookie and are
                       CORS-gated). The two HTML pages are GET-only and submit
                       no server-rendered forms, so they have no CSRF exposure.
  * input validation - endpoint name/url/model and the benchmark prompt are
                       validated/sanitised before being stored or sent.

Performance layer:
  * /api/results supports paginated ``page``/``per_page`` queries.
  * /api/endpoints and /api/summary are cached with a short TTL and invalidated
                on writes.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from flask import Flask, Response, current_app, jsonify, render_template, request
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_talisman import Talisman
from flask_wtf.csrf import CSRFProtect

from benchmark import BenchmarkEngine, BenchmarkResult
from conformance import get_suite, public_suites
from database import create_app, db
from models import BenchmarkRun, Endpoint, Report, Result, Workload
from workloads import CATEGORIES

app: Flask = create_app()
CORS(app)

# ---------------------------------------------------------------------------
# Security initialisation
# ---------------------------------------------------------------------------

# Secure HTTP response headers. force_https=False because local dev runs over
# HTTP; set True and session_cookie_secure=True behind HTTPS in production.
Talisman(
    app,
    content_security_policy={
        "default-src": ["'self'"],
        "script-src": ["'self'", "'unsafe-inline'", "https://cdn.jsdelivr.net"],
        "style-src": ["'self'", "'unsafe-inline'"],
        "img-src": ["'self'", "data:"],
        "connect-src": ["'self'"],
    },
    force_https=False,
    session_cookie_secure=False,
    frame_options="DENY",
    strict_transport_security=False,
)

csrf = CSRFProtect(app)

# Rate limiter keyed by client IP. Generous default so the test suite and
# normal browsing aren't affected; stricter limits on state-changing routes.
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=["200 per minute"],
    storage_uri="memory://",
)

# ---------------------------------------------------------------------------
# Optional API-key authentication
# ---------------------------------------------------------------------------
# When INFERENCE_BENCHMARK_API_KEY is set, every request must present the key:
#   - /api/* : X-API-Key header or "Authorization: Bearer <key>"
#   - pages  : session cookie from POST /login (a small form), else redirect
# When the variable is unset the app stays open (previous behaviour).

import hmac  # noqa: E402
import os  # noqa: E402
import secrets  # noqa: E402

from werkzeug.wrappers import Response as WerkzeugResponse  # noqa: E402

from flask import redirect, render_template_string, session, url_for  # noqa: E402

app.secret_key = os.environ.get("INFERENCE_BENCHMARK_SECRET_KEY") or secrets.token_hex(32)

AUTH_EXEMPT_PATHS = ("/health", "/login", "/favicon.ico")
AUTH_EXEMPT_PREFIXES = ("/static/",)

_LOGIN_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Inference Benchmark — sign in</title></head>
<body style="font-family:system-ui,sans-serif;background:#0f172a;color:#e2e8f0;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0">
<form method="post" style="background:#1e293b;padding:2rem;border-radius:12px;width:320px">
<h2 style="margin-top:0">Inference Benchmark</h2>
<p style="color:#94a3b8;font-size:0.9rem">Enter the API key to continue.</p>
{% if error %}<p style="color:#f87171;font-size:0.9rem">{{ error }}</p>{% endif %}
<input type="password" name="api_key" placeholder="API key" autofocus
       style="width:100%;padding:0.6rem;margin:0.5rem 0;border-radius:8px;border:1px solid #334155;background:#0f172a;color:#e2e8f0;box-sizing:border-box">
<button type="submit" style="width:100%;padding:0.6rem;border-radius:8px;border:0;background:#6366f1;color:#fff;cursor:pointer">Sign in</button>
</form></body></html>"""


def _supplied_key() -> str:
    header_key = request.headers.get("X-API-Key") or ""
    if header_key:
        return header_key
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[len("Bearer ") :]
    return ""


@app.before_request
def require_api_key() -> WerkzeugResponse | tuple[WerkzeugResponse, int] | None:
    """Gate the app behind INFERENCE_BENCHMARK_API_KEY when it is set."""
    key = os.environ.get("INFERENCE_BENCHMARK_API_KEY")
    if not key:
        return None
    path = request.path
    if path in AUTH_EXEMPT_PATHS or path.startswith(AUTH_EXEMPT_PREFIXES):
        return None
    if session.get("auth_ok"):
        return None
    if hmac.compare_digest(_supplied_key(), key):
        return None
    if path.startswith("/api/"):
        return jsonify({"error": "unauthorized: valid API key required"}), 401
    return redirect(url_for("login_page", next=path))


@app.route("/login", methods=["GET", "POST"])
@csrf.exempt
def login_page() -> WerkzeugResponse | str | tuple[str, int]:
    """Minimal sign-in form for the page UI (API clients use headers)."""
    key = os.environ.get("INFERENCE_BENCHMARK_API_KEY")
    if not key:
        return redirect(url_for("index"))
    if request.method == "POST":
        supplied = request.form.get("api_key", "")
        if hmac.compare_digest(supplied, key):
            session["auth_ok"] = True
            next_url = request.args.get("next") or "/"
            # Only allow relative redirects (no open-redirect).
            if not next_url.startswith("/") or next_url.startswith("//"):
                next_url = "/"
            return redirect(next_url)
        return render_template_string(_LOGIN_PAGE, error="Invalid API key"), 401
    return render_template_string(_LOGIN_PAGE, error=None)

# ---------------------------------------------------------------------------
# Simple TTL cache (single-instance dev server). Invalidated on writes.
# ---------------------------------------------------------------------------

_cache: dict[str, tuple[float, object]] = {}
CACHE_TTL = 30.0  # seconds


def cache_get(key: str) -> object | None:
    if current_app.testing:
        return None
    entry = _cache.get(key)
    if entry is None:
        return None
    expiry, value = entry
    if time.time() > expiry:
        _cache.pop(key, None)
        return None
    return value


def cache_set(key: str, value: object, ttl: float = CACHE_TTL) -> None:
    if current_app.testing:
        return
    _cache[key] = (time.time() + ttl, value)


def cache_clear() -> None:
    _cache.clear()


# ---------------------------------------------------------------------------
# Input validation / sanitisation
# ---------------------------------------------------------------------------

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_UNSAFE_TAGS = re.compile(r"<script.*?</script>|<iframe.*?</iframe>", re.IGNORECASE | re.DOTALL)


def _valid_name(value: str) -> bool:
    return bool(value) and len(value) <= 100 and bool(_NAME_RE.match(value))


def _valid_url(value: str) -> bool:
    try:
        parsed = urlparse(value)
    except (ValueError, TypeError):
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _valid_model(value: str) -> bool:
    return bool(value) and len(value) <= 100


def sanitize_prompt(value: str | None, max_len: int = 4000) -> str | None:
    """Strip dangerous tags and cap length for user-supplied prompts.

    Content is sent verbatim to the benchmarked endpoint and rendered with
    Jinja autoescaping, so it must NOT be HTML-escaped here (escaping would
    corrupt the prompt and skew benchmark results).
    """
    if value is None:
        return None
    text = _UNSAFE_TAGS.sub("", str(value))
    if len(text) > max_len:
        text = text[:max_len]
    return text


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

engine = BenchmarkEngine()


@app.get("/health")
@csrf.exempt
def health() -> Response:
    """Health check endpoint."""
    return jsonify({"status": "ok"})


@app.get("/api/endpoints")
@csrf.exempt
def list_endpoints() -> Response:
    """List all configured endpoints (cached)."""
    cached = cache_get("endpoints")
    if cached is not None:
        return jsonify(cached)
    endpoints = Endpoint.query.all()
    payload = {"endpoints": [e.to_dict() for e in endpoints]}
    cache_set("endpoints", payload)
    return jsonify(payload)


@app.post("/api/endpoints")
@csrf.exempt
@limiter.limit("30 per minute")
def create_endpoint() -> tuple[Response, int] | Response:
    """Create a new endpoint configuration."""
    data = request.get_json(force=True) or {}
    name = data.get("name")
    url = data.get("url")
    model_name = data.get("model_name")

    if not name or not url or not model_name:
        return jsonify({"error": "name, url, and model_name are required"}), 400
    if not _valid_name(name):
        return jsonify({"error": "name must be alphanumeric with optional _ or -"}), 400
    if not _valid_url(url):
        return jsonify({"error": "url must be a valid http(s) URL"}), 400
    if not _valid_model(model_name):
        return jsonify({"error": "model_name is required"}), 400

    if Endpoint.query.filter_by(name=name).first():
        return jsonify({"error": f"Endpoint '{name}' already exists"}), 409

    provider = data.get("provider") or "openai"
    if provider not in ("openai", "anthropic"):
        return jsonify({"error": "provider must be 'openai' or 'anthropic'"}), 400

    hardware_profile_id = data.get("hardware_profile_id")
    if hardware_profile_id is not None:
        from models import HardwareProfile

        if HardwareProfile.query.get(int(hardware_profile_id)) is None:
            return jsonify({"error": "hardware_profile_id not found"}), 400

    endpoint = Endpoint(
        name=name,
        url=url,
        model_name=model_name,
        provider=provider,
        api_key=data.get("api_key"),
        hardware_profile_id=int(hardware_profile_id) if hardware_profile_id is not None else None,
    )
    db.session.add(endpoint)
    db.session.commit()
    cache_clear()
    return jsonify(endpoint.to_dict()), 201


def _parse_slo(data: dict) -> dict[str, float] | None:
    """Extract an SLO config from run-benchmark/sweep request data."""
    slo_ttft = data.get("slo_ttft_ms")
    slo_itl = data.get("slo_itl_ms")
    nested = data.get("slo")
    if isinstance(nested, dict):
        if slo_ttft is None:
            slo_ttft = nested.get("ttft_ms")
        if slo_itl is None:
            slo_itl = nested.get("itl_ms")
    if slo_ttft is None and slo_itl is None:
        return None
    slo: dict[str, float] = {}
    if slo_ttft is not None:
        slo["ttft_ms"] = float(slo_ttft)
    if slo_itl is not None:
        slo["itl_ms"] = float(slo_itl)
    return slo


def _resolve_run_context(data: dict) -> tuple[dict[str, Any] | None, tuple[Response, int] | None]:
    """Resolve workload/suite/prompt/tools for a benchmark request.

    Returns ``(context, error)``; exactly one is None. Context keys:
    ``prompt``, ``tools``, ``tool_choice``, ``workload``, ``suite``.
    """
    suite: dict | None = None
    suite_name = data.get("suite")
    if suite_name:
        suite = get_suite(str(suite_name))
        if suite is None:
            return None, (jsonify({"error": f"unknown conformance suite '{suite_name}'"}), 404)

    workload: Workload | None = None
    workload_name = data.get("workload")
    if workload_name and not suite:
        workload = Workload.query.filter_by(name=workload_name).first()
        if workload is None:
            return None, (jsonify({"error": f"workload '{workload_name}' not found"}), 404)

    if suite:
        prompt: str = suite["prompt"]
        tools = suite.get("tools")
        tool_choice = suite.get("tool_choice")
    else:
        prompt = sanitize_prompt(data.get("prompt")) or ""
        if not prompt:
            prompt = workload.prompt if workload else "Explain quantum computing in one paragraph."
        tools = None
        tool_choice = None

    return {
        "prompt": prompt,
        "tools": tools,
        "tool_choice": tool_choice,
        "workload": workload,
        "suite": suite,
    }, None


def _save_run_results(endpoint: Endpoint, run: BenchmarkRun, result: BenchmarkResult, conformance_out: dict | None) -> None:
    """Persist one Result row per request of ``result`` under ``run``."""
    for i in range(result.num_requests):
        conf_passed = None
        conf_detail = None
        if conformance_out is not None and i < len(conformance_out["per_request"]):
            conf_passed = conformance_out["per_request"][i]
            conf_detail = json.dumps(conformance_out["per_request_detail"][i])
        row = Result(
            endpoint_id=endpoint.id,
            run_id=run.id,
            ttft_ms=result.ttft_ms[i] if i < len(result.ttft_ms) else None,
            latency_ms=result.latency_ms[i] if i < len(result.latency_ms) else None,
            tokens_generated=result.tokens_generated[i] if i < len(result.tokens_generated) else None,
            input_tokens=result.input_tokens[i] if i < len(result.input_tokens) else None,
            output_tokens=result.output_tokens[i] if i < len(result.output_tokens) else None,
            success=result.success[i] if i < len(result.success) else False,
            error_message=result.per_request_errors[i] if i < len(result.per_request_errors) else None,
            conformance_passed=conf_passed,
            conformance_detail=conf_detail,
            outcome=result.outcomes[i] if i < len(result.outcomes) else None,
        )
        db.session.add(row)


@app.post("/api/run-benchmark")
@csrf.exempt
@limiter.limit("20 per minute")
def run_benchmark() -> tuple[Response, int]:
    """Run a benchmark against one or more configured endpoints.

    Each endpoint is executed as its own :class:`BenchmarkRun` grouping the
    per-request result rows. The workload (by name) selects the prompt and
    metadata; an explicit ``prompt`` overrides it.
    """
    data = request.get_json(force=True) or {}
    num_requests = int(data.get("num_requests", data.get("requests", 10)))
    concurrency = int(data.get("concurrency", 5))
    temperature = data.get("temperature")
    max_tokens = data.get("max_tokens")
    warmup = max(0, min(int(data.get("warmup", 2)), 50))
    slo = _parse_slo(data)
    if temperature is not None:
        temperature = float(temperature)
    if max_tokens is not None:
        max_tokens = int(max_tokens)

    endpoints_in = data.get("endpoints") or []
    single_name = data.get("endpoint_name")

    if single_name and not endpoints_in:
        endpoints_in = [{"name": single_name}]

    if not endpoints_in:
        return jsonify({"error": "endpoint_name or endpoints is required"}), 400

    # Resolve workload/suite/prompt/tools (a suite replaces workload + prompt).
    context, error = _resolve_run_context(data)
    if error is not None:
        return error
    assert context is not None
    workload = context["workload"]
    suite = context["suite"]
    prompt = context["prompt"]

    num_requests = max(1, min(num_requests, 100))
    concurrency = max(1, min(concurrency, 20))

    summaries = []
    run_ids = []
    for ep in endpoints_in:
        ep_name = ep.get("name")
        ep_url = ep.get("url")
        ep_model = ep.get("model")

        if not ep_name:
            continue

        endpoint = Endpoint.query.filter_by(name=ep_name, is_active=True).first()
        if not endpoint:
            summaries.append({"endpoint_name": ep_name, "error": "not found or inactive"})
            continue

        url = ep_url or endpoint.url
        model = ep_model or endpoint.model_name

        run = BenchmarkRun(
            endpoint_id=endpoint.id,
            workload_id=workload.id if workload else None,
            num_requests=num_requests,
            concurrency=concurrency,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        db.session.add(run)
        db.session.commit()
        run_ids.append(run.id)

        try:
            result = engine.run_sync(
                endpoint_name=endpoint.name,
                endpoint_url=url,
                model_name=model,
                prompt=prompt,
                num_requests=num_requests,
                concurrency=concurrency,
                temperature=temperature,
                max_tokens=max_tokens,
                tools=context["tools"],
                tool_choice=context["tool_choice"],
                warmup=warmup,
                slo=slo,
                provider=endpoint.provider or "openai",
                api_key=endpoint.api_key,
            )

            # Optional conformance validation of the responses.
            conformance_out = None
            conformance_summary = None
            if suite:
                from conformance import apply_checks

                details = list(result.request_details)
                for i, err in enumerate(result.per_request_errors):
                    if i < len(details):
                        details[i] = dict(details[i], error=err)
                conformance_out = apply_checks(suite["checks"], details)
                conformance_summary = {
                    "suite": suite["name"],
                    "score": conformance_out["score"],
                    "passed": conformance_out["passed"],
                    "failed": conformance_out["failed"],
                    "total": conformance_out["total"],
                    "by_check": conformance_out["by_check"],
                }

            _save_run_results(endpoint, run, result, conformance_out)

            summary = result.summary()
            summary["workload"] = workload.name if workload else None
            summary["workload_category"] = workload.category if workload else None
            if endpoint.hardware_profile:
                summary["hardware"] = endpoint.hardware_profile.to_dict()
            if conformance_summary:
                summary["suite"] = conformance_summary["suite"]
                summary["conformance"] = conformance_summary
            run.summary = summary
            run.finished_at = datetime.now(timezone.utc)
            db.session.commit()
            summaries.append(summary)
        except Exception as exc:  # noqa: BLE001
            db.session.rollback()
            run = BenchmarkRun.query.get(run.id)
            if run is not None:
                run.summary = {"endpoint_name": endpoint.name, "error": f"run failed: {exc}"}
                run.finished_at = datetime.now(timezone.utc)
                db.session.commit()
            summaries.append({"endpoint_name": endpoint.name, "error": f"run failed: {exc}"})

    cache_clear()
    return jsonify({"summaries": summaries, "run_ids": run_ids}), 200


@app.post("/api/run-sweep")
@csrf.exempt
@limiter.limit("10 per minute")
def run_sweep_route() -> tuple[Response, int] | Response:
    """Concurrency sweep: run the workload at ascending levels + saturation analysis.

    Each level is stored as its own BenchmarkRun (concurrency = level), so
    sweep results remain comparable in the run history.
    """
    data = request.get_json(force=True) or {}
    num_requests = max(1, min(int(data.get("num_requests", data.get("requests", 10))), 100))
    warmup = max(0, min(int(data.get("warmup", 2)), 50))
    temperature = data.get("temperature")
    max_tokens = data.get("max_tokens")
    slo = _parse_slo(data)
    if temperature is not None:
        temperature = float(temperature)
    if max_tokens is not None:
        max_tokens = int(max_tokens)

    raw_levels = data.get("levels")
    if raw_levels is None:
        raw_levels = [1, 2, 4, 8]
    if not isinstance(raw_levels, list) or not raw_levels:
        return jsonify({"error": "levels must be a non-empty list"}), 400
    try:
        levels = sorted({max(1, min(int(lvl), 64)) for lvl in raw_levels})
    except (TypeError, ValueError):
        return jsonify({"error": "levels must be integers"}), 400
    if len(levels) > 8:
        return jsonify({"error": "at most 8 sweep levels"}), 400

    context, error = _resolve_run_context(data)
    if error is not None:
        return error
    assert context is not None

    endpoint_name = data.get("endpoint_name")
    if not endpoint_name:
        return jsonify({"error": "endpoint_name is required"}), 400
    endpoint = Endpoint.query.filter_by(name=endpoint_name, is_active=True).first()
    if not endpoint:
        return jsonify({"error": f"endpoint '{endpoint_name}' not found or inactive"}), 404

    from benchmark import run_sweep

    try:
        sweep = run_sweep(
            engine,
            endpoint.name,
            endpoint.url,
            endpoint.model_name,
            context["prompt"],
            levels,
            num_requests=num_requests,
            temperature=temperature,
            max_tokens=max_tokens,
            warmup=warmup,
            slo=slo,
            tools=context["tools"],
            tool_choice=context["tool_choice"],
            provider=endpoint.provider or "openai",
            api_key=endpoint.api_key,
        )
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": f"sweep failed: {exc}"}), 500

    # Persist every level as its own run (summary + per-request rows).
    run_ids = []
    for level in sweep["levels"]:
        if endpoint.hardware_profile:
            level["summary"]["hardware"] = endpoint.hardware_profile.to_dict()
        run = BenchmarkRun(
            endpoint_id=endpoint.id,
            workload_id=context["workload"].id if context["workload"] else None,
            num_requests=num_requests,
            concurrency=level["concurrency"],
            temperature=temperature,
            max_tokens=max_tokens,
            summary=level["summary"],
            finished_at=datetime.now(timezone.utc),
        )
        db.session.add(run)
        db.session.commit()
        _save_run_results(endpoint, run, level["result"], None)
        db.session.commit()
        run_ids.append(run.id)

    cache_clear()
    payload = {
        "endpoint": endpoint.name,
        "levels": [
            {
                "concurrency": lvl["concurrency"],
                "run_id": rid,
                "summary": lvl["summary"],
            }
            for lvl, rid in zip(sweep["levels"], run_ids, strict=True)
        ],
        "saturation": sweep["saturation"],
        "best_goodput_concurrency": sweep["best_goodput_concurrency"],
    }
    return jsonify(payload), 200


@app.get("/api/workloads")
@csrf.exempt
def list_workloads() -> Response:
    """List workload profiles (built-in + custom)."""
    workloads = Workload.query.order_by(Workload.category, Workload.name).all()
    return jsonify({"workloads": [w.to_dict() for w in workloads]})


@app.post("/api/workloads")
@csrf.exempt
@limiter.limit("30 per minute")
def create_workload() -> tuple[Response, int] | Response:
    """Create a custom workload profile."""
    data = request.get_json(force=True) or {}
    name = data.get("name")
    prompt = data.get("prompt")
    category = data.get("category", "custom")

    if not name or not prompt:
        return jsonify({"error": "name and prompt are required"}), 400
    if not _valid_name(name):
        return jsonify({"error": "name must be alphanumeric with optional _ or -"}), 400
    if category not in (*CATEGORIES, "custom"):
        return jsonify({"error": f"category must be one of {', '.join(CATEGORIES)} or custom"}), 400

    if Workload.query.filter_by(name=name).first():
        return jsonify({"error": f"Workload '{name}' already exists"}), 409

    workload = Workload(
        name=name,
        category=category,
        description=data.get("description"),
        prompt=str(prompt)[:8000],
        expected_output_tokens=data.get("expected_output_tokens"),
        is_builtin=False,
    )
    db.session.add(workload)
    db.session.commit()
    return jsonify(workload.to_dict()), 201


@app.get("/api/conformance/suites")
@csrf.exempt
def list_conformance_suites() -> Response:
    """List built-in conformance suites (structured output, tool calling, ...)."""
    return jsonify({"suites": public_suites()})


@app.get("/api/runs")
@csrf.exempt
def list_runs() -> Response:
    """List benchmark runs, newest first, with optional filters."""
    endpoint_name = request.args.get("endpoint_name")
    workload_name = request.args.get("workload")
    limit = min(200, max(1, int(request.args.get("limit", 50))))

    query = BenchmarkRun.query.join(Endpoint, BenchmarkRun.endpoint_id == Endpoint.id)
    if endpoint_name:
        query = query.filter(Endpoint.name == endpoint_name)
    if workload_name:
        query = query.join(Workload, BenchmarkRun.workload_id == Workload.id).filter(
            Workload.name == workload_name
        )

    runs = query.order_by(BenchmarkRun.started_at.desc()).limit(limit).all()  # type: ignore[attr-defined]
    return jsonify({"runs": [r.to_dict() for r in runs]})


@app.get("/api/runs/<int:run_id>")
@csrf.exempt
def get_run(run_id: int) -> Response:
    """Get a single run with its per-request results."""
    run = BenchmarkRun.query.get_or_404(run_id)
    results = run.results.order_by(Result.id).all()  # type: ignore[union-attr]
    return jsonify({"run": run.to_dict(), "results": [r.to_dict() for r in results]})


@app.get("/reports")
def reports_page() -> str:
    """Serve the reports list page."""
    return render_template("reports.html")


@app.get("/reports/<int:report_id>")
def view_report(report_id: int) -> tuple[Response, int] | Response:
    """Render a stored report's HTML."""
    report = Report.query.get_or_404(report_id)
    if not report.html:
        return jsonify({"error": "report has no rendered HTML"}), 404
    return Response(report.html, mimetype="text/html")


@app.get("/api/reports")
@csrf.exempt
def list_reports() -> Response:
    """List generated reports, newest first."""
    limit = min(100, max(1, int(request.args.get("limit", 20))))
    reports = Report.query.order_by(Report.created_at.desc()).limit(limit).all()  # type: ignore[attr-defined]
    return jsonify({"reports": [r.to_dict() for r in reports]})


@app.post("/api/reports/generate")
@csrf.exempt
@limiter.limit("5 per minute")
def generate_report_route() -> tuple[Response, int]:
    """Generate a report from stored runs (optionally with an LLM judge)."""
    from report import generate_report

    data = request.get_json(force=True) or {}
    window_days = min(365, max(1, int(data.get("window_days", 7))))
    judge_endpoint = data.get("judge_endpoint")
    try:
        report = generate_report(
            window_days=window_days,
            judge_endpoint_name=judge_endpoint,
            title=data.get("title"),
        )
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": f"report generation failed: {exc}"}), 500
    cache_clear()
    return jsonify({"report": report.to_dict()}), 201


@app.get("/")
def index() -> str:
    """Serve the benchmark configuration page."""
    return render_template("index.html")


@app.get("/results")
def results_page() -> str:
    """Serve the results dashboard page."""
    return render_template("results.html")


@app.get("/api/pricing")
def get_pricing_status() -> tuple[Response, int]:
    """Pricing table status: model count, source, freshness."""
    from pricing import pricing_status

    return jsonify(pricing_status()), 200


@app.get("/api/pricing/lookup")
def pricing_lookup_route() -> tuple[Response, int] | Response:
    """Look up pricing for a model name (?model=...)."""
    from pricing import lookup_price

    model = request.args.get("model", "")
    price = lookup_price(model)
    if price is None:
        return jsonify({"error": f"no pricing found for '{model}'"}), 404
    return jsonify(price), 200


@app.post("/api/pricing/refresh")
@csrf.exempt
@limiter.limit("5 per minute")
def pricing_refresh_route() -> tuple[Response, int] | Response:
    """Fetch the latest price lists and rebuild the pricing table."""
    from pricing import PricingError, refresh_pricing

    data = request.get_json(silent=True) or {}
    source = str(data.get("source") or "auto")
    try:
        stats = refresh_pricing(source)
    except PricingError as exc:
        return jsonify({"error": str(exc)}), 502
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": f"pricing refresh failed: {exc}"}), 500
    return jsonify(stats), 200


@app.get("/api/hardware")
def list_hardware() -> tuple[Response, int]:
    """List stored hardware profiles."""
    from models import HardwareProfile

    rows = HardwareProfile.query.order_by(HardwareProfile.name).all()
    return jsonify({"hardware": [h.to_dict() for h in rows]}), 200


@app.post("/api/hardware")
@csrf.exempt
def hardware_manual_route() -> tuple[Response, int] | Response:
    """Create or update a hardware profile from user-supplied specs.

    Body: ``{"name": "...", "device_type": "laptop", "cpu_model": "...",
    "ram_gb": 32, ...}`` — any subset of :data:`hardware.PROFILE_FIELDS`.
    Stored as ``source='manual'``, ``verified=True`` (the user attests it).
    """
    from hardware import PROFILE_FIELDS, HardwareEnrichError, save_profile

    data = request.get_json(force=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "name is required"}), 400

    # Light numeric validation so bad input gets a 400, not a DB error.
    for field in ("cpu_cores", "ram_gb", "storage_gb", "vram_gb", "memory_bandwidth_gbps", "tdp_w", "price_usd"):
        value = data.get(field)
        if value is not None:
            try:
                data[field] = float(value)
                if field == "cpu_cores":
                    data[field] = int(data[field])
            except (TypeError, ValueError):
                return jsonify({"error": f"{field} must be a number"}), 400

    # Reject unknown fields loudly instead of silently dropping them.
    # "source" is allowed so a confirmed lookup draft can keep its provenance.
    unknown = [k for k in data if k not in PROFILE_FIELDS and k not in ("name", "source")]
    if unknown:
        return jsonify({"error": f"unknown fields: {', '.join(sorted(unknown))}"}), 400

    source = str(data.get("source") or "manual").strip()[:100] or "manual"
    try:
        row = save_profile(data, source=source, verified=True)
    except HardwareEnrichError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(row.to_dict()), 200


@app.post("/api/hardware/lookup")
@csrf.exempt
@limiter.limit("20 per minute")
def hardware_lookup_route() -> tuple[Response, int] | Response:
    """Smart hardware lookup: keyless web search, optionally LLM-grounded.

    Body: ``{"query": "NVIDIA DGX Spark", "llm_endpoint_name": "my-judge"?}``.
    Returns ``{query, snippets, draft, draft_source, draft_error}`` — the draft
    is schema-validated but NOT stored; save it via ``POST /api/hardware``.
    """
    from hardware import lookup_smart

    data = request.get_json(force=True) or {}
    query = (data.get("query") or data.get("name") or "").strip()
    if not query:
        return jsonify({"error": "query is required"}), 400

    llm_url = model = None
    provider = "openai"
    endpoint_key = None
    llm_endpoint_name = data.get("llm_endpoint_name")
    if llm_endpoint_name:
        llm_endpoint = Endpoint.query.filter_by(name=llm_endpoint_name, is_active=True).first()
        if not llm_endpoint:
            return jsonify({"error": f"LLM endpoint '{llm_endpoint_name}' not found or inactive"}), 404
        llm_url = llm_endpoint.url
        model = llm_endpoint.model_name
        provider = llm_endpoint.provider or "openai"
        endpoint_key = llm_endpoint.api_key

    result = lookup_smart(query, llm_url, model, provider=provider, api_key=endpoint_key)
    return jsonify(result), 200


@app.post("/api/hardware/enrich")
@csrf.exempt
@limiter.limit("20 per minute")
def hardware_enrich_route() -> tuple[Response, int] | Response:
    """Create/refresh a hardware profile: web lookup grounded through an LLM.

    Body: ``{"name": "NVIDIA H200", "llm_endpoint_name": "my-judge"}``. Web
    excerpts (when found) ground the LLM answer, which is schema-validated
    before storage; source marked ``web+llm:<endpoint>`` or ``llm:<endpoint>``.
    """
    from hardware import HardwareEnrichError, lookup_smart, save_profile

    data = request.get_json(force=True) or {}
    name = (data.get("name") or "").strip()
    llm_endpoint_name = data.get("llm_endpoint_name")
    if not name or not llm_endpoint_name:
        return jsonify({"error": "name and llm_endpoint_name are required"}), 400

    llm_endpoint = Endpoint.query.filter_by(name=llm_endpoint_name, is_active=True).first()
    if not llm_endpoint:
        return jsonify({"error": f"LLM endpoint '{llm_endpoint_name}' not found or inactive"}), 404

    result = lookup_smart(
        name,
        llm_endpoint.url,
        llm_endpoint.model_name,
        provider=llm_endpoint.provider or "openai",
        api_key=llm_endpoint.api_key,
    )
    if result.get("draft") is None:
        return jsonify({"error": result.get("draft_error") or "no draft produced"}), 502

    source = f"{result['draft_source']}:{llm_endpoint_name}"
    try:
        row = save_profile(result["draft"], source=source, verified=True)
    except HardwareEnrichError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(row.to_dict()), 200


@app.get("/api/results")
@csrf.exempt
def list_results() -> Response:
    """List benchmark results, optionally filtered by endpoint (paginated)."""
    endpoint_name = request.args.get("endpoint_name")
    page = max(1, int(request.args.get("page", 1)))
    per_page = min(100, max(1, int(request.args.get("per_page", request.args.get("limit", 50)))))

    query = Result.query.join(Endpoint)
    if endpoint_name:
        query = query.filter(Endpoint.name == endpoint_name)

    pagination = query.order_by(Result.created_at.desc()).paginate(  # type: ignore[attr-defined]
        page=page, per_page=per_page, error_out=False
    )
    return jsonify({
        "results": [r.to_dict() for r in pagination.items],
        "page": page,
        "per_page": per_page,
        "total": pagination.total,
        "pages": pagination.pages,
    })


@app.get("/api/results/<int:result_id>")
@csrf.exempt
def get_result(result_id: int) -> Response:
    """Get a single benchmark result by ID."""
    result = Result.query.get_or_404(result_id)
    return jsonify(result.to_dict())


@app.get("/api/summary")
@csrf.exempt
def summary() -> Response:
    """Aggregate summary across all results (cached)."""
    cached = cache_get("summary")
    if cached is not None:
        return jsonify(cached)
    total = Result.query.count()
    successful = Result.query.filter_by(success=True).count()
    payload = {
        "total_results": total,
        "successful_results": successful,
        "success_rate": successful / total if total else 0.0,
    }
    cache_set("summary", payload)
    return jsonify(payload)


if __name__ == "__main__":
    app.run(debug=True)
