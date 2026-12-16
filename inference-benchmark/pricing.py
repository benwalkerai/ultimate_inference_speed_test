"""Model pricing: fetch per-token prices from public sources, store them in
the database, and estimate run costs.

Sources (no API key required):

- **OpenRouter** ``/api/v1/models`` — primary. Light (~1.5 MB), curated chat
  models, per-token ``prompt``/``completion`` pricing.
- **LiteLLM** ``model_prices_and_context_window.json`` — fallback. Broadest
  coverage (7k+ entries incl. bedrock/vertex/azure variants), per-token costs.

The table is built/updated by :func:`refresh_pricing` (CLI ``price refresh``,
``POST /api/pricing/refresh``) and looked up best-effort by normalized model
name (:func:`lookup_price`: exact id → alias → suffix). :func:`estimate_cost`
turns a run's token totals into an estimated USD cost.
"""

from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

OPENROUTER_URL = "https://openrouter.ai/api/v1/models"
LITELLM_URL = (
    "https://raw.githubusercontent.com/BerriAI/litellm/main/"
    "model_prices_and_context_window.json"
)
USER_AGENT = "inference-benchmark/1.0 (pricing lookup)"
STALE_AFTER_HOURS = 168  # weekly report cadence


class PricingError(RuntimeError):
    """Raised when no pricing data could be fetched from any source."""


def _fetch_json(url: str, timeout: int = 30) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _parse_openrouter(payload: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for model in payload.get("data", []):
        model_id = model.get("id")
        pricing = model.get("pricing") or {}
        if not model_id:
            continue
        prompt_price = pricing.get("prompt")
        completion_price = pricing.get("completion")
        if prompt_price is None or completion_price is None:
            continue
        try:
            inp = float(prompt_price)
            out = float(completion_price)
        except (TypeError, ValueError):
            continue
        rows.append(
            {
                "model_id": str(model_id).lower(),
                "display_name": model.get("name") or str(model_id),
                "input_per_mtok": inp * 1_000_000,
                "output_per_mtok": out * 1_000_000,
                "source": "openrouter",
            }
        )
    return rows


def _parse_litellm(payload: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key, entry in payload.items():
        if not isinstance(entry, dict) or entry.get("mode") != "chat":
            continue
        inp = entry.get("input_cost_per_token")
        out = entry.get("output_cost_per_token")
        if inp is None or out is None:
            continue
        try:
            rows.append(
                {
                    "model_id": str(key).lower(),
                    "display_name": str(key),
                    "input_per_mtok": float(inp) * 1_000_000,
                    "output_per_mtok": float(out) * 1_000_000,
                    "source": "litellm",
                }
            )
        except (TypeError, ValueError):
            continue
    return rows


def refresh_pricing(source: str = "auto") -> dict[str, Any]:
    """Fetch prices and replace the stored table atomically.

    ``source``: ``auto`` (OpenRouter first, LiteLLM on failure), or one of
    ``openrouter`` / ``litellm``. Returns stats; raises :class:`PricingError`
    when nothing could be fetched.
    """
    from database import db
    from models import ModelPricing

    candidates = ["openrouter", "litellm"] if source == "auto" else [source]
    if source not in ("auto", "openrouter", "litellm"):
        raise PricingError(f"unknown pricing source '{source}'")

    rows: list[dict[str, Any]] = []
    used_source: str | None = None
    errors: list[str] = []
    for src in candidates:
        try:
            if src == "openrouter":
                rows = _parse_openrouter(_fetch_json(OPENROUTER_URL))
            else:
                rows = _parse_litellm(_fetch_json(LITELLM_URL))
            if not rows:
                raise PricingError("source returned no priced models")
            used_source = src
            break
        except Exception as exc:  # noqa: BLE001 — try the next source
            errors.append(f"{src}: {exc}")

    if not rows or used_source is None:
        raise PricingError("no pricing data fetched (" + "; ".join(errors) + ")")

    now = datetime.now(timezone.utc)
    seen: set[str] = set()
    ModelPricing.query.delete()
    for row in rows:
        if row["model_id"] in seen:
            continue
        seen.add(row["model_id"])
        db.session.add(
            ModelPricing(
                model_id=row["model_id"],
                alias=row["model_id"].rsplit("/", 1)[-1],
                display_name=row["display_name"],
                input_per_mtok=row["input_per_mtok"],
                output_per_mtok=row["output_per_mtok"],
                source=used_source,
                fetched_at=now,
            )
        )
    db.session.commit()
    return {
        "stored": len(seen),
        "source": used_source,
        "fetched_at": now.isoformat(),
        "errors": errors,
    }


def pricing_status() -> dict[str, Any]:
    """Table stats for the UI: model count, source, freshness."""
    from database import db
    from models import ModelPricing
    from sqlalchemy import func

    count = ModelPricing.query.count()
    latest = db.session.query(func.max(ModelPricing.fetched_at)).scalar()
    source = ModelPricing.query.with_entities(ModelPricing.source).first()
    stale = True
    if latest is not None:
        if latest.tzinfo is None:
            latest = latest.replace(tzinfo=timezone.utc)
        stale = latest < datetime.now(timezone.utc) - timedelta(hours=STALE_AFTER_HOURS)
    return {
        "models": count,
        "source": source[0] if source else None,
        "refreshed_at": latest.isoformat() if latest else None,
        "stale": stale,
        "stale_after_hours": STALE_AFTER_HOURS,
    }


def _normalize(name: str | None) -> str:
    return (name or "").strip().lower()


def lookup_price(model_name: str | None) -> dict[str, Any] | None:
    """Best-effort price lookup: exact id → alias (last segment) → suffix."""
    from models import ModelPricing

    query = _normalize(model_name)
    if not query:
        return None

    def _to_dict(row: ModelPricing) -> dict[str, Any]:
        return {
            "model_id": row.model_id,
            "display_name": row.display_name,
            "alias": row.alias,
            "input_per_mtok": row.input_per_mtok,
            "output_per_mtok": row.output_per_mtok,
            "source": row.source,
        }

    row = ModelPricing.query.filter_by(model_id=query).first()
    if row is not None:
        return _to_dict(row)

    alias = query.rsplit("/", 1)[-1]
    row = ModelPricing.query.filter_by(alias=alias).order_by(ModelPricing.model_id).first()
    if row is not None:
        return _to_dict(row)

    # Suffix match: "gpt-4o" should find "openai/gpt-4o" and vice versa.
    row = (
        ModelPricing.query.filter(ModelPricing.model_id.like(f"%/{query}"))  # type: ignore[attr-defined]
        .order_by(ModelPricing.model_id)
        .first()
    )
    if row is None and alias != query:
        row = (
            ModelPricing.query.filter(ModelPricing.model_id.like(f"%/{alias}"))  # type: ignore[attr-defined]
            .order_by(ModelPricing.model_id)
            .first()
        )
    return _to_dict(row) if row is not None else None


def estimate_cost(
    model_name: str | None, input_tokens: int, output_tokens: int
) -> dict[str, Any] | None:
    """Estimated USD cost for a run's token totals; None when unpriced."""
    price = lookup_price(model_name)
    if price is None:
        return None
    input_cost = input_tokens / 1_000_000 * price["input_per_mtok"]
    output_cost = output_tokens / 1_000_000 * price["output_per_mtok"]
    return {
        "pricing_source": price["source"],
        "matched_model": price["model_id"],
        "input_per_mtok": round(price["input_per_mtok"], 4),
        "output_per_mtok": round(price["output_per_mtok"], 4),
        "input_cost_usd": round(input_cost, 6),
        "output_cost_usd": round(output_cost, 6),
        "estimated_cost_usd": round(input_cost + output_cost, 6),
    }
