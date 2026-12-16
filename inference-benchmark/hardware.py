"""Hardware profiles: curated accelerator specs + LLM-assisted enrichment.

Purpose: benchmark endpoints by *hardware*, not just by model name. Linking an
endpoint to a hardware profile lets runs carry cost/spec context (VRAM, memory
bandwidth, TDP, price) so throughput and cost numbers can be normalised
against what the hardware can actually do.

Two data paths:

1. **Curated seeds** (:data:`BUILTIN_HARDWARE`) — approximate public specs and
   street prices for common accelerators. Marked ``verified=False``; they are
   a starting point, not procurement truth.
2. **LLM enrichment** (:func:`enrich_from_llm`) — ask a configured LLM
   endpoint for a hardware's specs/price as strict JSON, validated against
   :data:`HARDWARE_SCHEMA` before storage. The response is machine-checked,
   never trusted blindly; unvalidated output is rejected.

An internet/MCP fetcher can be added later behind the same interface; the
extension point is :func:`enrich` (try fetchers in order).
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any

HARDWARE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "minLength": 1},
        "vram_gb": {"type": ["number", "null"], "minimum": 0},
        "memory_bandwidth_gbps": {"type": ["number", "null"], "minimum": 0},
        "tdp_w": {"type": ["number", "null"], "minimum": 0},
        "price_usd": {"type": ["number", "null"], "minimum": 0},
        "notes": {"type": ["string", "null"]},
    },
    "required": ["name"],
    "additionalProperties": False,
}

_ENRICH_SYSTEM_PROMPT = (
    "You are a hardware database. Respond with ONLY a JSON object (no markdown, "
    "no commentary) describing the requested GPU/accelerator with exactly these "
    "keys: name (string), vram_gb (number or null), memory_bandwidth_gbps "
    "(number or null), tdp_w (number or null), price_usd (approximate current "
    "street price in USD, number or null), notes (string or null). Use your "
    "best knowledge; use null for anything you are unsure about."
)

# Approximate public specs + street prices (curated 2026-12). Unverified.
BUILTIN_HARDWARE: list[dict[str, Any]] = [
    {"name": "NVIDIA A100 80GB SXM", "vram_gb": 80, "memory_bandwidth_gbps": 2039, "tdp_w": 400, "price_usd": 15000},
    {"name": "NVIDIA A100 40GB", "vram_gb": 40, "memory_bandwidth_gbps": 1555, "tdp_w": 300, "price_usd": 8000},
    {"name": "NVIDIA H100 SXM 80GB", "vram_gb": 80, "memory_bandwidth_gbps": 3350, "tdp_w": 700, "price_usd": 30000},
    {"name": "NVIDIA H200 141GB", "vram_gb": 141, "memory_bandwidth_gbps": 4800, "tdp_w": 700, "price_usd": 35000},
    {"name": "NVIDIA B200 180GB", "vram_gb": 180, "memory_bandwidth_gbps": 8000, "tdp_w": 1000, "price_usd": 40000},
    {"name": "NVIDIA L40S 48GB", "vram_gb": 48, "memory_bandwidth_gbps": 864, "tdp_w": 350, "price_usd": 8000},
    {"name": "NVIDIA RTX 4090 24GB", "vram_gb": 24, "memory_bandwidth_gbps": 1008, "tdp_w": 450, "price_usd": 2000},
    {"name": "NVIDIA A10G 24GB", "vram_gb": 24, "memory_bandwidth_gbps": 600, "tdp_w": 150, "price_usd": 3000},
    {"name": "NVIDIA T4 16GB", "vram_gb": 16, "memory_bandwidth_gbps": 300, "tdp_w": 70, "price_usd": 2000},
    {"name": "AMD Instinct MI300X 192GB", "vram_gb": 192, "memory_bandwidth_gbps": 5300, "tdp_w": 750, "price_usd": 20000},
    {"name": "AMD Instinct MI250X 128GB", "vram_gb": 128, "memory_bandwidth_gbps": 3277, "tdp_w": 560, "price_usd": 10000},
]

CURATED_SOURCE = "curated-approx-2026-12"


class HardwareEnrichError(RuntimeError):
    """Raised when LLM enrichment fails or returns invalid data."""


def seed_hardware() -> int:
    """Insert built-in hardware profiles that do not exist yet. Idempotent."""
    from database import db
    from models import HardwareProfile

    existing = {h.name for h in HardwareProfile.query.all()}
    added = 0
    for spec in BUILTIN_HARDWARE:
        if spec["name"] not in existing:
            db.session.add(
                HardwareProfile(
                    source=CURATED_SOURCE,
                    verified=False,
                    notes="Approximate public specs / street price; verify before decisions.",
                    **spec,
                )
            )
            added += 1
    if added:
        db.session.commit()
    return added


def _post_json(url: str, payload: dict, headers: dict, timeout: int = 60) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data: dict[str, Any] = json.loads(resp.read().decode())
        return data


def enrich_from_llm(
    hardware_name: str,
    llm_url: str,
    model: str,
    provider: str = "openai",
    api_key: str | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    """Ask an LLM endpoint for a hardware profile; validate and return it.

    Works with OpenAI-compatible and Anthropic endpoints (non-streaming).
    Raises :class:`HardwareEnrichError` on transport failure, unparseable
    output, or schema-invalid data.
    """
    import jsonschema

    prompt = f"Describe the hardware: {hardware_name}"
    headers: dict[str, str] = {}
    if provider == "anthropic":
        base = llm_url.rstrip("/")
        if not base.endswith("/messages"):
            llm_url = base + ("/messages" if base.endswith("/v1") else "/v1/messages")
        headers["anthropic-version"] = "2023-06-01"
        if api_key:
            headers["x-api-key"] = api_key
        payload = {
            "model": model,
            "max_tokens": 512,
            "temperature": 0,
            "system": _ENRICH_SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": prompt}],
        }
    else:
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": _ENRICH_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
        }

    try:
        body = _post_json(llm_url, payload, headers, timeout)
    except Exception as exc:  # noqa: BLE001
        raise HardwareEnrichError(f"LLM call failed: {exc}") from exc

    if provider == "anthropic":
        text = "".join(
            block.get("text", "")
            for block in body.get("content", [])
            if isinstance(block, dict) and block.get("type") == "text"
        )
    else:
        choices = body.get("choices") or []
        text = (choices[0].get("message", {}).get("content", "") if choices else "") or ""

    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise HardwareEnrichError(f"LLM returned non-JSON output: {text[:200]!r}") from exc
    if not isinstance(data, dict):
        raise HardwareEnrichError("LLM output is not a JSON object")

    try:
        jsonschema.validate(data, HARDWARE_SCHEMA)
    except jsonschema.ValidationError as exc:
        raise HardwareEnrichError(f"LLM output failed schema validation: {exc.message}") from exc

    data.setdefault("name", hardware_name)
    return data
