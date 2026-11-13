"""Flask application with REST API for running and retrieving benchmarks."""

from __future__ import annotations

from flask import Flask, jsonify, request, render_template, Response
from flask_cors import CORS

from benchmark import BenchmarkEngine
from database import create_app, db
from models import Endpoint, Result

app: Flask = create_app()
CORS(app)

engine = BenchmarkEngine()


@app.get("/health")
def health() -> dict[str, str]:
    """Health check endpoint."""
    return jsonify({"status": "ok"})


@app.get("/api/endpoints")
def list_endpoints() -> Response:
    """List all configured endpoints."""
    endpoints = Endpoint.query.all()
    return jsonify({"endpoints": [e.to_dict() for e in endpoints]})


@app.post("/api/endpoints")
def create_endpoint() -> tuple[Response, int] | Response:
    """Create a new endpoint configuration."""
    data = request.get_json(force=True) or {}
    name = data.get("name")
    url = data.get("url")
    model_name = data.get("model_name")

    if not name or not url or not model_name:
        return jsonify({"error": "name, url, and model_name are required"}), 400

    if Endpoint.query.filter_by(name=name).first():
        return jsonify({"error": f"Endpoint '{name}' already exists"}), 409

    endpoint = Endpoint(name=name, url=url, model_name=model_name)
    db.session.add(endpoint)
    db.session.commit()
    return jsonify(endpoint.to_dict()), 201


@app.post("/api/run-benchmark")
def run_benchmark() -> tuple[Response, int]:
    """Run a benchmark against one or more configured endpoints."""
    data = request.get_json(force=True) or {}
    num_requests = int(data.get("num_requests", 10))
    concurrency = int(data.get("concurrency", 5))
    prompt = data.get("prompt") or "Explain quantum computing in one paragraph."
    endpoints_in = data.get("endpoints") or []
    single_name = data.get("endpoint_name")

    if single_name and not endpoints_in:
        endpoints_in = [{"name": single_name}]

    if not endpoints_in:
        return jsonify({"error": "endpoint_name or endpoints is required"}), 400

    summaries = []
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

        result = engine.run_sync(
            endpoint_name=endpoint.name,
            endpoint_url=url,
            model_name=model,
            prompt=prompt,
            num_requests=num_requests,
            concurrency=concurrency,
        )

        # Persist each request as a Result row
        for i in range(result.num_requests):
            row = Result(
                endpoint_id=endpoint.id,
                ttft_ms=result.ttft_ms[i] if i < len(result.ttft_ms) else None,
                latency_ms=result.latency_ms[i] if i < len(result.latency_ms) else None,
                tokens_generated=result.tokens_generated[i] if i < len(result.tokens_generated) else None,
                input_tokens=result.input_tokens[i] if i < len(result.input_tokens) else None,
                output_tokens=result.output_tokens[i] if i < len(result.output_tokens) else None,
                success=result.success[i] if i < len(result.success) else False,
                error_message=result.errors[i] if i < len(result.errors) else None,
            )
            db.session.add(row)
        db.session.commit()

        summaries.append(result.summary())

    return jsonify({"summaries": summaries}), 200


@app.get("/")
def index() -> str:
    """Serve the benchmark configuration page."""
    return render_template("index.html")


@app.get("/results")
def results_page() -> str:
    """Serve the results dashboard page."""
    return render_template("results.html")


@app.get("/api/results")
def list_results() -> Response:
    """List benchmark results, optionally filtered by endpoint."""
    endpoint_name = request.args.get("endpoint_name")
    limit = int(request.args.get("limit", 50))

    query = Result.query.join(Endpoint)
    if endpoint_name:
        query = query.filter(Endpoint.name == endpoint_name)

    results = query.order_by(Result.created_at.desc()).limit(limit).all()
    return jsonify({"results": [r.to_dict() for r in results]})


@app.get("/api/results/<int:result_id>")
def get_result(result_id: int):
    """Get a single benchmark result by ID."""
    result = Result.query.get_or_404(result_id)
    return jsonify(result.to_dict())


@app.get("/api/summary")
def summary() -> Response:
    """Aggregate summary across all results."""
    total = Result.query.count()
    successful = Result.query.filter_by(success=True).count()
    return jsonify({
        "total_results": total,
        "successful_results": successful,
        "success_rate": successful / total if total else 0.0,
    })