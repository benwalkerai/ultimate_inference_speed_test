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
            endpoint = Endpoint(name=adhoc_name, url=url, model_name=model, is_active=True)
            db.session.add(endpoint)
            db.session.commit()
        elif endpoint.url != url or endpoint.model_name != model:
            endpoint.url = url
            endpoint.model_name = model
            db.session.commit()
        return endpoint
    click.echo("Either --endpoint or both --url and --model are required.", err=True)
    return None


def _persist_result(endpoint: Endpoint, result) -> None:
    """Persist a BenchmarkResult as Result rows in the database."""
    for i in range(result.num_requests):
        row = Result(
            endpoint_id=endpoint.id,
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
@click.option(
    "--prompt",
    default="Explain quantum computing in simple terms.",
    help="Prompt to send for inference.",
)
@click.option("--num-requests", default=10, type=int, help="Number of requests.")
@click.option("--concurrency", default=5, type=int, help="Max concurrent requests.")
@click.pass_context
def run(
    ctx: click.Context,
    endpoint: str | None,
    url: str | None,
    model: str | None,
    prompt: str,
    num_requests: int,
    concurrency: int,
) -> None:
    """Run a benchmark and persist results to the database."""
    cfg = ctx.obj.get("config", {})
    endpoint = endpoint or cfg.get("endpoint")
    url = url or cfg.get("url")
    model = model or cfg.get("model")
    prompt = prompt or cfg.get("prompt", prompt)
    num_requests = num_requests or cfg.get("num_requests", num_requests)
    concurrency = concurrency or cfg.get("concurrency", concurrency)

    _get_app()
    target = _ensure_endpoint(name=endpoint, url=url, model=model)
    if target is None:
        sys.exit(1)

    click.echo(
        f"Running benchmark against '{target.name}' ({target.url}) "
        f"model={target.model_name} requests={num_requests} concurrency={concurrency} ..."
    )

    engine = BenchmarkEngine()
    result = engine.run_sync(
        endpoint_name=target.name,
        endpoint_url=target.url,
        model_name=target.model_name,
        prompt=prompt,
        num_requests=num_requests,
        concurrency=concurrency,
    )

    _persist_result(target, result)
    summary = result.summary()
    click.echo("\nBenchmark complete.")
    click.echo(_format_summary(summary))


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


if __name__ == "__main__":
    cli()
