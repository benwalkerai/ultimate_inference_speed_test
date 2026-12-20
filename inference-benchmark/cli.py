"""Command-line interface for the Ultimate Inference Speed Test.

Provides `run`, `list-results`, and `export` commands so benchmarks can be
executed without the web interface. Configuration can be supplied via a JSON
config file (``--config``) or command-line options.

Examples:

    # Run a benchmark against a configured endpoint by name
    uv run python cli.py run --endpoint "local-llama" --num-requests 20

    # Run against an ad-hoc URL
    uv run python cli.py run --url http://localhost:8080/v1/chat/completions \
        --model llama-3 --num-requests 10 --concurrency 3

    # List recent results
    uv run python cli.py list-results --limit 20

    # Export all results to JSON
    uv run python cli.py export --format json --output results.json
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import sys
from pathlib import Path

import click

from benchmark import BenchmarkEngine
from database import create_app, db
from models import Endpoint, Result


def _load_config(config_path: str | None) -> dict:
    """Load configuration from a JSON file, returning an empty dict if absent."""
    if not config_path:
        return {}
    path = Path(config_path)
    if not path.exists():
        click.echo(f"Config file not found: {config_path}", err=True)
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        click.echo(f"Failed to read config file {config_path}: {exc}", err=True)
        return {}


def _get_app():
    """Create the Flask app and push an app context for DB access."""
    app = create_app()
    ctx = app.app_context()
    ctx.push()
    return app


def _ensure_endpoint(
    name: str | None,
    url: str | None,
    model: str | None,
    provider: str = "openai",
    api_key: str | None = None,
) -> Endpoint | None:
    """Resolve an endpoint by name, or reuse/create one for an ad-hoc url/model.

    Ad-hoc endpoints get a stable name derived from a hash of the URL so
    repeat runs against the same URL reuse the same row instead of colliding
    on the unique name constraint.

    Returns the Endpoint row, or None if it cannot be resolved.
    """
    if name:
        endpoint = Endpoint.query.filter_by(name=name).first()
        if endpoint:
            return endpoint
        click.echo(f"Endpoint '{name}' not found in database.", err=True)
        return None
    if url and model:
        adhoc_name = f"adhoc-{hashlib.sha1(url.encode('utf-8')).hexdigest()[:10]}"
        endpoint = Endpoint.query.filter_by(name=adhoc_name).first()
        if endpoint is None:
            endpoint = Endpoint(
                name=adhoc_name,
                url=url,
                model_name=model,
                provider=provider,
                api_key=api_key,
                is_active=True,
            )
            db.session.add(endpoint)
            db.session.commit()
        elif endpoint.url != url or endpoint.model_name != model:
            endpoint.url = url
            endpoint.model_name = model
            db.session.commit()
        return endpoint
    click.echo("Either --endpoint or both --url and --model are required.", err=True)
    return None


def _persist_result(
    endpoint: Endpoint,
    result,
    workload_name: str | None = None,
    conformance_out: dict | None = None,
    suite_name: str | None = None,
) -> None:
    """Persist a BenchmarkResult as a BenchmarkRun with its per-request rows."""
    import json
    from datetime import datetime, timezone

    from models import BenchmarkRun, Workload

    workload = Workload.query.filter_by(name=workload_name).first() if workload_name else None
    summary = result.summary()
    if endpoint.hardware_profile:
        summary["hardware"] = endpoint.hardware_profile.to_dict()
    if suite_name:
        summary["suite"] = suite_name
        if conformance_out:
            summary["conformance"] = {
                "suite": suite_name,
                "score": conformance_out["score"],
                "passed": conformance_out["passed"],
                "failed": conformance_out["failed"],
                "total": conformance_out["total"],
                "by_check": conformance_out["by_check"],
            }
    run = BenchmarkRun(
        endpoint_id=endpoint.id,
        workload_id=workload.id if workload else None,
        num_requests=result.num_requests,
        concurrency=result.concurrency,
        summary=summary,
        finished_at=datetime.now(timezone.utc),
    )
    db.session.add(run)
    db.session.commit()

    for i in range(result.num_requests):
        conf_passed = None
        conf_detail = None
        if conformance_out and i < len(conformance_out["per_request"]):
            conf_passed = conformance_out["per_request"][i]
            conf_detail = json.dumps(conformance_out["per_request_detail"][i])
        row = Result(
            endpoint_id=endpoint.id,
            run_id=run.id,
            ttft_ms=result.ttft_ms[i] if i < len(result.ttft_ms) else None,
            latency_ms=result.latency_ms[i] if i < len(result.latency_ms) else None,
            tokens_generated=(
                result.tokens_generated[i] if i < len(result.tokens_generated) else None
            ),
            input_tokens=(
                result.input_tokens[i] if i < len(result.input_tokens) else None
            ),
            output_tokens=(
                result.output_tokens[i] if i < len(result.output_tokens) else None
            ),
            success=result.success[i] if i < len(result.success) else False,
            error_message=result.per_request_errors[i] if i < len(result.per_request_errors) else None,
            conformance_passed=conf_passed,
            conformance_detail=conf_detail,
            outcome=result.outcomes[i] if i < len(result.outcomes) else None,
        )
        db.session.add(row)
    db.session.commit()


def _format_summary(summary: dict) -> str:
    """Format a benchmark summary dict into a human-readable string."""
    lines = [
        f"Endpoint: {summary.get('endpoint_name')}",
        f"Model: {summary.get('model_name')}",
        f"Requests: {summary.get('num_requests')}",
        f"Concurrency: {summary.get('concurrency')}",
        f"Successful: {summary.get('successful_requests')}",
        f"Failed: {summary.get('failed_requests')}",
        f"Success Rate: {summary.get('success_rate', 0) * 100:.1f}%",
    ]
    for key in ("ttft_ms", "latency_ms", "tokens_per_second"):
        stats = summary.get(key) or {}
        lines.append(
            f"  {key}: min={stats.get('min')} max={stats.get('max')} "
            f"mean={stats.get('mean')} p50={stats.get('p50')} "
            f"p95={stats.get('p95')} p99={stats.get('p99')}"
        )
    cost = summary.get("cost")
    if cost:
        lines.append(
            f"  Est. cost: ${cost['estimated_cost_usd']:.6f} "
            f"({cost['matched_model']} via {cost['pricing_source']}: "
            f"${cost['input_per_mtok']}/M in, ${cost['output_per_mtok']}/M out)"
        )
    return "\n".join(lines)


@click.group()
@click.option(
    "--config",
    type=click.Path(exists=True, dir_okay=False),
    default=None,
    envvar="INFERENCE_BENCHMARK_CONFIG",
    help="Path to JSON configuration file.",
)
@click.pass_context
def cli(ctx: click.Context, config: str | None) -> None:
    """Ultimate Inference Speed Test CLI."""
    ctx.obj = {"config": _load_config(config)}


@cli.command()
@click.option("--endpoint", default=None, help="Name of a configured endpoint.")
@click.option("--url", default=None, help="Endpoint URL (ad-hoc benchmark).")
@click.option("--model", default=None, help="Model name (ad-hoc benchmark).")
@click.option("--workload", default=None, help="Workload profile name (provides the prompt).")
@click.option(
    "--suite",
    default=None,
    help="Built-in conformance suite (structured-output, tool-calling, "
    "no-tool-call, format-constraints). Runs with deterministic validation.",
)
@click.option(
    "--prompt",
    default=None,
    help="Prompt to send for inference (overrides --workload).",
)
@click.option("--num-requests", default=10, type=int, help="Number of requests.")
@click.option("--concurrency", default=5, type=int, help="Max concurrent requests.")
@click.option("--temperature", default=None, type=float, help="Sampling temperature.")
@click.option("--max-tokens", default=None, type=int, help="Cap on generated tokens.")
@click.option(
    "--warmup",
    default=2,
    type=int,
    help="Requests excluded from metrics, sent before profiling (default 2; 0 disables).",
)
@click.option("--slo-ttft-ms", default=None, type=float, help="TTFT SLO (ms) for goodput.")
@click.option("--slo-itl-ms", default=None, type=float, help="Inter-token latency SLO (ms) for goodput.")
@click.option(
    "--provider",
    default=None,
    type=click.Choice(["openai", "anthropic"]),
    help="Endpoint API dialect (default: openai; env ANTHROPIC_API_KEY used when anthropic).",
)
@click.option("--api-key", default=None, help="API key for the endpoint (stored with it).")
@click.pass_context
def run(
    ctx: click.Context,
    endpoint: str | None,
    url: str | None,
    model: str | None,
    workload: str | None,
    suite: str | None,
    prompt: str | None,
    num_requests: int,
    concurrency: int,
    temperature: float | None,
    max_tokens: int | None,
    warmup: int,
    slo_ttft_ms: float | None,
    slo_itl_ms: float | None,
    provider: str | None,
    api_key: str | None,
) -> None:
    """Run a benchmark and persist results to the database."""
    cfg = ctx.obj.get("config", {})
    endpoint = endpoint or cfg.get("endpoint")
    url = url or cfg.get("url")
    model = model or cfg.get("model")
    workload = workload or cfg.get("workload")
    suite = suite or cfg.get("suite")
    num_requests = num_requests or cfg.get("num_requests", num_requests)
    concurrency = concurrency or cfg.get("concurrency", concurrency)

    import os

    provider = provider or cfg.get("provider") or "openai"
    api_key = api_key or cfg.get("api_key")
    if provider == "anthropic" and not api_key:
        api_key = os.environ.get("ANTHROPIC_API_KEY")

    _get_app()
    target = _ensure_endpoint(name=endpoint, url=url, model=model, provider=provider, api_key=api_key)
    if target is None:
        sys.exit(1)

    # A conformance suite carries its own prompt, tools, and checks.
    suite_spec = None
    if suite:
        from conformance import get_suite

        suite_spec = get_suite(suite)
        if suite_spec is None:
            click.echo(f"Unknown suite '{suite}'. Run 'cli.py suites' to list them.", err=True)
            sys.exit(1)

    # Resolve the prompt: explicit --prompt wins, then workload, then default.
    if prompt is None:
        prompt = cfg.get("prompt")
    if prompt is None and suite_spec:
        prompt = suite_spec["prompt"]
    if prompt is None and workload:
        from models import Workload

        wl = Workload.query.filter_by(name=workload).first()
        if wl is None:
            click.echo(f"Workload '{workload}' not found in database.", err=True)
            sys.exit(1)
        prompt = wl.prompt
    if prompt is None:
        prompt = "Explain quantum computing in simple terms."

    click.echo(
        f"Running benchmark against '{target.name}' ({target.url}) "
        f"model={target.model_name} requests={num_requests} concurrency={concurrency} "
        f"workload={workload or 'custom'} suite={suite or '-'} ..."
    )

    engine = BenchmarkEngine()
    slo = None
    if slo_ttft_ms is not None or slo_itl_ms is not None:
        slo = {}
        if slo_ttft_ms is not None:
            slo["ttft_ms"] = slo_ttft_ms
        if slo_itl_ms is not None:
            slo["itl_ms"] = slo_itl_ms
    result = engine.run_sync(
        endpoint_name=target.name,
        endpoint_url=target.url,
        model_name=target.model_name,
        prompt=prompt,
        num_requests=num_requests,
        concurrency=concurrency,
        temperature=temperature,
        max_tokens=max_tokens,
        tools=suite_spec.get("tools") if suite_spec else None,
        tool_choice=suite_spec.get("tool_choice") if suite_spec else None,
        warmup=warmup,
        slo=slo,
        provider=provider,
        api_key=api_key,
    )

    conformance_out = None
    if suite_spec:
        from conformance import apply_checks

        details = list(result.request_details)
        for i, err in enumerate(result.per_request_errors):
            if i < len(details):
                details[i] = dict(details[i], error=err)
        conformance_out = apply_checks(suite_spec["checks"], details)

    _persist_result(
        target,
        result,
        workload_name=workload,
        conformance_out=conformance_out,
        suite_name=suite,
    )
    summary = result.summary()
    summary["workload"] = workload
    click.echo("\nBenchmark complete.")
    click.echo(_format_summary(summary))
    outcomes = summary.get("outcomes") or {}
    if outcomes:
        click.echo(f"Outcomes: {outcomes}  (good requests: {summary.get('good_request_fraction', 0) * 100:.0f}%)")
    slo_block = summary.get("slo")
    if slo_block:
        goodput = slo_block.get("goodput")
        click.echo(
            f"Goodput (SLO {slo_block['configured']}): {slo_block['slo_meeting_requests']}/{summary['num_requests']} "
            f"meet SLO ({slo_block['slo_attainment'] * 100:.0f}%) · "
            f"{goodput:.2f} req/s" if goodput is not None else "no goodput"
        )
    if conformance_out:
        pct = conformance_out["score"] * 100
        click.echo(
            f"\nConformance ({suite}): {conformance_out['passed']}/{conformance_out['total']} "
            f"passed ({pct:.0f}%)"
        )
        for check_name, counts in conformance_out["by_check"].items():
            click.echo(f"  {check_name}: {counts['passed']}/{counts['total']}")


@cli.command()
@click.option("--endpoint", default=None, help="Name of a configured endpoint.")
@click.option("--url", default=None, help="Endpoint URL (ad-hoc).")
@click.option("--model", default=None, help="Model name (ad-hoc).")
@click.option("--workload", default=None, help="Workload profile name (provides the prompt).")
@click.option("--prompt", default=None, help="Prompt to send (overrides --workload).")
@click.option(
    "--levels",
    default="1,2,4,8",
    help="Comma-separated concurrency levels (default 1,2,4,8; max 8 levels).",
)
@click.option("--num-requests", default=10, type=int, help="Requests per level.")
@click.option("--warmup", default=2, type=int, help="Warmup requests per level (excluded).")
@click.option("--slo-ttft-ms", default=None, type=float, help="TTFT SLO (ms) for goodput.")
@click.option("--slo-itl-ms", default=None, type=float, help="ITL SLO (ms) for goodput.")
@click.option(
    "--provider",
    default=None,
    type=click.Choice(["openai", "anthropic"]),
    help="Endpoint API dialect (default: openai).",
)
@click.option("--api-key", default=None, help="API key for the endpoint.")
@click.pass_context
def sweep(
    ctx: click.Context,
    endpoint: str | None,
    url: str | None,
    model: str | None,
    workload: str | None,
    prompt: str | None,
    levels: str,
    num_requests: int,
    warmup: int,
    slo_ttft_ms: float | None,
    slo_itl_ms: float | None,
    provider: str | None,
    api_key: str | None,
) -> None:
    """Concurrency sweep: find where throughput saturates for this workload."""
    from benchmark import run_sweep

    cfg = ctx.obj.get("config", {})
    endpoint = endpoint or cfg.get("endpoint")
    url = url or cfg.get("url")
    model = model or cfg.get("model")
    workload = workload or cfg.get("workload")

    _get_app()
    target = _ensure_endpoint(name=endpoint, url=url, model=model, provider=provider, api_key=api_key)
    if target is None:
        sys.exit(1)

    if prompt is None:
        prompt = cfg.get("prompt")
    if prompt is None and workload:
        from models import Workload

        wl = Workload.query.filter_by(name=workload).first()
        if wl is None:
            click.echo(f"Workload '{workload}' not found in database.", err=True)
            sys.exit(1)
        prompt = wl.prompt
    if prompt is None:
        prompt = "Explain quantum computing in simple terms."

    try:
        level_list = sorted({max(1, int(part)) for part in levels.split(",") if part.strip()})
    except ValueError:
        click.echo("--levels must be comma-separated integers, e.g. 1,2,4,8", err=True)
        sys.exit(1)
    if not level_list or len(level_list) > 8:
        click.echo("Provide 1-8 concurrency levels.", err=True)
        sys.exit(1)

    import os

    provider = provider or cfg.get("provider") or "openai"
    api_key = api_key or cfg.get("api_key")
    if provider == "anthropic" and not api_key:
        api_key = os.environ.get("ANTHROPIC_API_KEY")

    slo = None
    if slo_ttft_ms is not None or slo_itl_ms is not None:
        slo = {}
        if slo_ttft_ms is not None:
            slo["ttft_ms"] = slo_ttft_ms
        if slo_itl_ms is not None:
            slo["itl_ms"] = slo_itl_ms

    click.echo(
        f"Sweeping '{target.name}' ({target.url}) model={target.model_name} "
        f"levels={level_list} requests/level={num_requests} warmup={warmup} ..."
    )

    engine = BenchmarkEngine()
    result = run_sweep(
        engine,
        target.name,
        target.url,
        target.model_name,
        prompt,
        level_list,
        num_requests=num_requests,
        warmup=warmup,
        slo=slo,
        provider=provider,
        api_key=api_key,
    )

    click.echo("\n%-12s %-14s %-14s %-12s %-12s" % ("Concurrency", "Agg tok/s", "Goodput req/s", "TTFT p50", "Success"))
    click.echo("-" * 70)
    for level in result["levels"]:
        s = level["summary"]
        slo_block = s.get("slo") or {}
        goodput = f"{slo_block['goodput']:.2f}" if slo_block.get("goodput") is not None else "—"
        click.echo(
            "%-12s %-14s %-14s %-12s %-12s"
            % (
                level["concurrency"],
                f"{s.get('aggregate_output_tps') or 0:.1f}",
                goodput,
                f"{(s.get('ttft_ms') or {}).get('p50') or 0:.0f} ms",
                f"{(s.get('success_rate') or 0) * 100:.0f}%",
            )
        )

    saturation = result["saturation"]
    click.echo("")
    if saturation.get("still_scaling") is None:
        click.echo("Not enough levels to analyse saturation.")
    elif saturation.get("still_scaling"):
        click.echo(
            f"Still scaling at the highest level tested ({level_list[-1]}) — "
            "raise the sweep ceiling to find saturation."
        )
    else:
        click.echo(
            f"Saturation detected at concurrency {saturation.get('saturation_concurrency')} "
            f"(throughput gains below {saturation['gain_threshold'] * 100:.0f}% per level)."
        )
    if result.get("best_goodput_concurrency") is not None:
        click.echo(
            f"Best goodput under SLO at concurrency {result['best_goodput_concurrency']}."
        )

    # Persist each level as its own run for history.
    for level in result["levels"]:
        _persist_result(target, level["result"], workload_name=workload)
    click.echo(f"Stored {len(result['levels'])} level runs.")


@cli.command()
def suites() -> None:
    """List built-in conformance suites."""
    from conformance import CONFORMANCE_SUITES

    click.echo(f"{'Name':<20} {'Checks':<45} Description")
    click.echo("-" * 110)
    for s in CONFORMANCE_SUITES:
        checks = ", ".join(c["name"] for c in s["checks"])
        click.echo(f"{s['name']:<20} {checks:<45} {s['label']}")
        click.echo(f"{'':<20} {s['description']}")


@cli.command()
def workloads() -> None:
    """List available workload profiles."""
    from models import Workload

    _get_app()
    rows = Workload.query.order_by(Workload.category, Workload.name).all()
    if not rows:
        click.echo("No workloads found.")
        return
    click.echo(f"{'Name':<20} {'Category':<14} {'~Out tokens':<12} {'Built-in':<9} Description")
    click.echo("-" * 100)
    for w in rows:
        click.echo(
            f"{w.name:<20} {w.category:<14} {str(w.expected_output_tokens or '-'):<12} "
            f"{'yes' if w.is_builtin else 'no':<9} {(w.description or '')[:40]}"
        )


@cli.command(name="list-results")
@click.option("--endpoint", default=None, help="Filter results by endpoint name.")
@click.option("--limit", default=50, type=int, help="Maximum number of results.")
@click.pass_context
def list_results(ctx: click.Context, endpoint: str | None, limit: int) -> None:
    """List benchmark results stored in the database."""
    cfg = ctx.obj.get("config", {})
    endpoint = endpoint or cfg.get("endpoint")

    _get_app()
    query = Result.query.join(Endpoint)
    if endpoint:
        query = query.filter(Endpoint.name == endpoint)
    results = query.order_by(Result.created_at.desc()).limit(limit).all()

    if not results:
        click.echo("No results found.")
        return

    click.echo(f"{'ID':<6} {'Endpoint':<24} {'Model':<18} {'TTFT(ms)':<10} "
               f"{'Latency(ms)':<12} {'Tokens':<8} {'Success':<8} {'Created'}")
    click.echo("-" * 95)
    for r in results:
        click.echo(
            f"{r.id:<6} {(r.endpoint.name if r.endpoint else ''):<24} {(r.endpoint.model_name if r.endpoint else ''):<18} "
            f"{r.ttft_ms!s:<10} {r.latency_ms!s:<12} {r.tokens_generated!s:<8} "
            f"{'Yes' if r.success else 'No':<8} {r.created_at.isoformat() if r.created_at else ''}"
        )


@cli.command()
@click.option("--endpoint", default=None, help="Filter results by endpoint name.")
@click.option("--limit", default=1000, type=int, help="Maximum number of results.")
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["json", "csv"], case_sensitive=False),
    default="json",
    help="Export format.",
)
@click.option(
    "--output",
    "output",
    type=click.Path(dir_okay=False),
    default=None,
    help="Output file path (defaults to stdout).",
)
@click.pass_context
def export(
    ctx: click.Context,
    endpoint: str | None,
    limit: int,
    fmt: str,
    output: str | None,
) -> None:
    """Export benchmark results to JSON or CSV."""
    cfg = ctx.obj.get("config", {})
    endpoint = endpoint or cfg.get("endpoint")

    _get_app()
    query = Result.query.join(Endpoint)
    if endpoint:
        query = query.filter(Endpoint.name == endpoint)
    results = query.order_by(Result.created_at.desc()).limit(limit).all()

    data = [r.to_dict() for r in results]

    if fmt == "json":
        payload = json.dumps(data, indent=2)
    else:
        rows = []
        for r in data:
            rows.append(
                [
                    r.get("id"),
                    r.get("endpoint_name"),
                    r.get("created_at"),
                    r.get("ttft_ms"),
                    r.get("latency_ms"),
                    r.get("tokens_generated"),
                    r.get("input_tokens"),
                    r.get("output_tokens"),
                    r.get("success"),
                    r.get("error_message"),
                ]
            )
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "id",
                "endpoint_name",
                "created_at",
                "ttft_ms",
                "latency_ms",
                "tokens_generated",
                "input_tokens",
                "output_tokens",
                "success",
                "error_message",
            ]
        )
        writer.writerows(rows)
        payload = buf.getvalue()

    if output:
        Path(output).write_text(payload, encoding="utf-8")
        click.echo(f"Exported {len(data)} results to {output} ({fmt})")
    else:
        click.echo(payload)


@cli.group()
def report() -> None:
    """Generate and list analysis reports."""


@report.command(name="generate")
@click.option("--window-days", default=7, type=int, help="Days of run history to aggregate.")
@click.option(
    "--judge-endpoint",
    default=None,
    help="Name of a configured endpoint to use as the LLM judge (enables intelligence ranking).",
)
@click.option("--title", default=None, help="Report title (defaults to a dated title).")
@click.option("--output", default=None, help="Also write the report HTML to this file.")
@click.pass_context
def report_generate(
    ctx: click.Context, window_days: int, judge_endpoint: str | None, title: str | None, output: str | None
) -> None:
    """Generate a performance report from stored benchmark runs."""
    from report import generate_report

    cfg = ctx.obj.get("config", {})
    _get_app()

    judge = judge_endpoint or cfg.get("judge_endpoint")
    try:
        rep = generate_report(
            window_days=window_days, judge_endpoint_name=judge, title=title, save=True
        )
    except Exception as exc:  # noqa: BLE001
        click.echo(f"Report generation failed: {exc}", err=True)
        sys.exit(1)

    click.echo(f"Report #{rep.id}: {rep.title}")
    click.echo(f"View it at: /reports/{rep.id}")
    if output:
        Path(output).write_text(rep.html or "", encoding="utf-8")
        click.echo(f"HTML written to: {output}")


@report.command(name="list")
@click.pass_context
def report_list(ctx: click.Context) -> None:
    """List generated reports."""
    from models import Report as ReportModel

    _get_app()
    rows = ReportModel.query.order_by(ReportModel.created_at.desc()).limit(20).all()  # type: ignore[attr-defined]
    if not rows:
        click.echo("No reports found. Generate one with: cli.py report generate")
        return
    for r in rows:
        click.echo(
            f"#{r.id:<4} {r.title}  (window {r.window_days}d, "
            f"created {r.created_at.isoformat() if r.created_at else '?'}; view at /reports/{r.id})"
        )


@cli.group()
def price() -> None:
    """Model pricing table (auto-built from public price lists)."""


@price.command(name="refresh")
@click.option(
    "--source",
    default="auto",
    type=click.Choice(["auto", "openrouter", "litellm"]),
    help="Price list source (auto: OpenRouter, falling back to LiteLLM).",
)
def price_refresh(source: str) -> None:
    """Fetch the latest price lists and rebuild the pricing table."""
    from pricing import PricingError, refresh_pricing

    _get_app()
    try:
        stats = refresh_pricing(source)
    except PricingError as exc:
        click.echo(f"Pricing refresh failed: {exc}", err=True)
        sys.exit(1)
    click.echo(
        f"Stored {stats['stored']} priced models from {stats['source']} "
        f"at {stats['fetched_at']}"
    )
    if stats["errors"]:
        click.echo("Warnings: " + "; ".join(stats["errors"]), err=True)


@price.command(name="lookup")
@click.argument("model")
def price_lookup(model: str) -> None:
    """Show pricing for MODEL (best-effort name matching)."""
    from pricing import lookup_price

    _get_app()
    p = lookup_price(model)
    if not p:
        click.echo(f"No pricing found for '{model}'", err=True)
        click.echo("Try: cli.py price refresh", err=True)
        sys.exit(1)
    click.echo(
        f"{p['display_name']} ({p['model_id']}, via {p['source']}): "
        f"${p['input_per_mtok']:.2f}/M input · ${p['output_per_mtok']:.2f}/M output"
    )


@price.command(name="list")
@click.option("--limit", default=30, type=int, help="Max rows to show.")
@click.option("--filter", "pattern", default=None, help="Substring filter on model id.")
def price_list(limit: int, pattern: str | None) -> None:
    """List stored pricing (newest table first)."""
    from models import ModelPricing

    _get_app()
    query = ModelPricing.query
    if pattern:
        query = query.filter(ModelPricing.model_id.contains(pattern.lower()))
    rows = query.order_by(ModelPricing.model_id).limit(limit).all()
    if not rows:
        click.echo("Pricing table is empty. Run: cli.py price refresh")
        return
    for r in rows:
        click.echo(
            f"{r.model_id:<55} ${r.input_per_mtok:>8.2f}/M in  "
            f"${r.output_per_mtok:>8.2f}/M out  [{r.source}]"
        )
    click.echo(f"… showing {len(rows)} rows")



@cli.group()
def hardware() -> None:
    """Hardware profiles (GPU specs + price) for endpoints."""


@hardware.command(name="list")
def hardware_list() -> None:
    """List stored hardware profiles."""
    from models import HardwareProfile

    _get_app()
    rows = HardwareProfile.query.order_by(HardwareProfile.name).all()
    if not rows:
        click.echo("No hardware profiles stored.")
        return
    click.echo(
        "%-34s %8s %12s %8s %12s  %s"
        % ("Name", "VRAM", "BW (GB/s)", "TDP", "Price", "Source")
    )
    click.echo("-" * 96)
    for h in rows:
        click.echo(
            "%-34s %8s %12s %8s %12s  %s%s"
            % (
                h.name[:34],
                h.vram_gb if h.vram_gb is not None else "—",
                h.memory_bandwidth_gbps if h.memory_bandwidth_gbps is not None else "—",
                h.tdp_w if h.tdp_w is not None else "—",
                f"${h.price_usd:,.0f}" if h.price_usd is not None else "—",
                h.source,
                "" if h.verified else " (unverified)",
            )
        )


@hardware.command(name="enrich")
@click.argument("name")
@click.option("--llm-endpoint", required=True, help="Configured endpoint used to look up specs.")
def hardware_enrich(name: str, llm_endpoint: str) -> None:
    """Fetch specs/price for NAME via an LLM endpoint (schema-validated)."""
    from hardware import HardwareEnrichError, enrich_from_llm
    from models import Endpoint as EpModel, HardwareProfile

    _get_app()
    ep = EpModel.query.filter_by(name=llm_endpoint, is_active=True).first()
    if not ep:
        click.echo(f"LLM endpoint '{llm_endpoint}' not found or inactive.", err=True)
        sys.exit(1)
    try:
        data = enrich_from_llm(name, ep.url, ep.model_name, ep.provider or "openai", ep.api_key)
    except HardwareEnrichError as exc:
        click.echo(f"Enrichment failed: {exc}", err=True)
        sys.exit(1)

    row = HardwareProfile.query.filter_by(name=name).first()
    if row is None:
        row = HardwareProfile(name=name)
        db.session.add(row)
    row.vram_gb = data.get("vram_gb")
    row.memory_bandwidth_gbps = data.get("memory_bandwidth_gbps")
    row.tdp_w = data.get("tdp_w")
    row.price_usd = data.get("price_usd")
    row.notes = data.get("notes")
    row.source = f"llm:{llm_endpoint}"
    row.verified = True
    db.session.commit()
    click.echo(
        f"Stored {row.name}: {row.vram_gb} GB, {row.memory_bandwidth_gbps} GB/s, "
        f"{row.tdp_w} W, ${row.price_usd} (via {row.source})"
    )


@hardware.command(name="lookup")
@click.argument("name")
@click.option("--llm-endpoint", default=None, help="Endpoint used to ground/structure the lookup.")
@click.option("--save", is_flag=True, help="Store the validated draft profile.")
def hardware_lookup(name: str, llm_endpoint: str | None, save: bool) -> None:
    """Smart lookup: keyless web search (+ optional LLM grounding) for NAME."""
    from hardware import lookup_smart, save_profile
    from models import Endpoint as EpModel

    _get_app()
    llm_url = model = provider = None
    ep_key = None
    if llm_endpoint:
        ep = EpModel.query.filter_by(name=llm_endpoint, is_active=True).first()
        if not ep:
            click.echo(f"LLM endpoint '{llm_endpoint}' not found or inactive.", err=True)
            sys.exit(1)
        llm_url = ep.url
        model = ep.model_name
        provider = ep.provider or "openai"
        ep_key = ep.api_key

    result = lookup_smart(name, llm_url, model, provider=provider or "openai", api_key=ep_key)

    if result["snippets"]:
        click.echo(f"Web findings for '{name}':")
        for snip in result["snippets"]:
            extract = snip["extract"]
            click.echo(f"\n--- {snip['title']} ---")
            click.echo(extract[:600] + ("..." if len(extract) > 600 else ""))
    else:
        click.echo("No web findings (offline, blocked, or nothing matched).")

    if result.get("draft_error"):
        click.echo(f"LLM draft failed: {result['draft_error']}", err=True)

    if result.get("draft"):
        click.echo("\nDraft profile (schema-validated):")
        for k, v in result["draft"].items():
            if v is not None:
                click.echo(f"  {k}: {v}")
        if save:
            row = save_profile(result["draft"], source=f"{result['draft_source']}:cli", verified=True)
            click.echo(f"Saved '{row.name}' (source={row.source}).")
        else:
            click.echo("\n(dry run — re-run with --save to store it)")
    else:
        click.echo("\nNo draft produced — use 'hardware add' to enter specs manually.")


@hardware.command(name="add")
@click.option("--name", required=True, help="Profile name (unique).")
@click.option("--device-type", default="gpu", type=click.Choice(["gpu", "system", "laptop", "workstation", "other"]))
@click.option("--cpu-model", default=None)
@click.option("--cpu-cores", default=None, type=int)
@click.option("--ram-gb", default=None, type=float)
@click.option("--ram-type", default=None)
@click.option("--storage-gb", default=None, type=float)
@click.option("--storage-type", default=None)
@click.option("--vram-gb", default=None, type=float)
@click.option("--bandwidth-gbps", default=None, type=float)
@click.option("--tdp-w", default=None, type=float)
@click.option("--price-usd", default=None, type=float)
@click.option("--notes", default=None)
def hardware_add(
    name: str,
    device_type: str,
    cpu_model: str | None,
    cpu_cores: int | None,
    ram_gb: float | None,
    ram_type: str | None,
    storage_gb: float | None,
    storage_type: str | None,
    vram_gb: float | None,
    bandwidth_gbps: float | None,
    tdp_w: float | None,
    price_usd: float | None,
    notes: str | None,
) -> None:
    """Add/update a hardware profile manually (e.g. your own laptop specs)."""
    from hardware import save_profile

    _get_app()
    data = {
        "name": name,
        "device_type": device_type,
        "cpu_model": cpu_model,
        "cpu_cores": cpu_cores,
        "ram_gb": ram_gb,
        "ram_type": ram_type,
        "storage_gb": storage_gb,
        "storage_type": storage_type,
        "vram_gb": vram_gb,
        "memory_bandwidth_gbps": bandwidth_gbps,
        "tdp_w": tdp_w,
        "price_usd": price_usd,
        "notes": notes,
    }
    row = save_profile(data, source="manual", verified=True)
    click.echo(
        f"Saved '{row.name}' ({row.device_type}): "
        f"{row.vram_gb or row.ram_gb or '?'} GB, {row.memory_bandwidth_gbps or '?'} GB/s, "
        f"${row.price_usd if row.price_usd is not None else '?'}"
    )


if __name__ == "__main__":
    cli()
