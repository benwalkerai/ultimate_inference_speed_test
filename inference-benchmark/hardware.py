"""Hardware profiles: curated specs + web/LLM-assisted lookup + manual entry.

Purpose: benchmark endpoints by *hardware*, not just by model name. Linking an
endpoint to a hardware profile lets runs carry cost/spec context (VRAM, memory
bandwidth, TDP, price, and for whole systems CPU/RAM/storage) so throughput and
cost numbers can be normalised against what the hardware can actually do.

Three data paths, in order of preference:

1. **Curated seeds** (:data:`BUILTIN_HARDWARE`) — public specs for common
   accelerators and AI systems. Marked ``verified=False`` unless sourced from
   vendor documentation; a starting point, not procurement truth.
2. **Smart lookup** (:func:`lookup_smart`) — keyless web search (Wikipedia
   search API) for reference material, optionally grounded through a configured
   LLM endpoint which returns a strict-JSON profile validated against
   :data:`HARDWARE_SCHEMA` before storage. Machine-checked, never trusted
   blindly; unvalidated output is rejected.
3. **Manual entry** (:func:`save_profile`) — the user knows their own laptop's
   specs; fill the form, stored as ``source='manual'``, ``verified=True``.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any

# Fields a profile can carry (used by save_profile / the manual API route).
PROFILE_FIELDS = (
    "device_type",
    "cpu_model",
    "cpu_cores",
    "ram_gb",
    "ram_type",
    "storage_gb",
    "storage_type",
    "vram_gb",
    "memory_bandwidth_gbps",
    "tdp_w",
    "price_usd",
    "notes",
)

_NUMERIC_FIELDS = ("cpu_cores", "ram_gb", "storage_gb", "vram_gb", "memory_bandwidth_gbps", "tdp_w", "price_usd")

HARDWARE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "minLength": 1},
        "device_type": {"type": ["string", "null"], "enum": ["gpu", "system", "laptop", "workstation", "other", None]},
        "cpu_model": {"type": ["string", "null"]},
        "cpu_cores": {"type": ["integer", "null"], "minimum": 0},
        "ram_gb": {"type": ["number", "null"], "minimum": 0},
        "ram_type": {"type": ["string", "null"]},
        "storage_gb": {"type": ["number", "null"], "minimum": 0},
        "storage_type": {"type": ["string", "null"]},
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
    "no commentary) describing the requested hardware with exactly these keys: "
    "name (string), device_type (one of gpu/system/laptop/workstation/other), "
    "cpu_model (string or null), cpu_cores (integer or null), ram_gb (number or "
    "null), ram_type (string or null), storage_gb (number or null), storage_type "
    "(string or null), vram_gb (number or null — for GPUs; for systems with "
    "unified memory put the capacity in ram_gb and leave vram_gb null), "
    "memory_bandwidth_gbps (number or null), tdp_w (number or null), price_usd "
    "(approximate current street price in USD, number or null), notes (string or "
    "null). For whole machines (laptops, mini-PCs, DGX-class systems) fill the "
    "CPU/RAM/storage fields as well. When reference material is provided, prefer "
    "it over your own knowledge but fill gaps from it; use null for anything you "
    "cannot determine."
)

# Approximate public specs + street prices (curated 2026-12). Unverified unless noted.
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
    {
        # Specs from NVIDIA's official DGX Spark product page / datasheet (2026-12).
        "name": "NVIDIA DGX Spark",
        "device_type": "system",
        "cpu_model": "NVIDIA GB10 Grace Blackwell (10x Cortex-X925 + 10x Cortex-A725)",
        "cpu_cores": 20,
        "ram_gb": 128,
        "ram_type": "LPDDR5X unified (coherent; 64GB OEM variant exists)",
        "storage_gb": 1000,
        "storage_type": "NVMe M.2 (1TB base, up to 4TB)",
        "memory_bandwidth_gbps": 273,
        "tdp_w": 140,
        "price_usd": None,  # street price varies by configuration and has moved since launch
        "notes": (
            "GB10 Grace Blackwell superchip, up to 1 PFLOP FP4; 256-bit memory interface; "
            "ConnectX-7 200GbE + 10GbE + WiFi 7; 240W PSU (140W GB10 TDP). Price varies "
            "by configuration — check current pricing."
        ),
        "source": "curated-nvidia-specs-2026-12",
        "verified": True,
    },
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
            row_spec = dict(spec)
            source = row_spec.pop("source", CURATED_SOURCE)
            verified = row_spec.pop("verified", False)
            row_spec.setdefault(
                "notes", "Approximate public specs / street price; verify before decisions."
            )
            db.session.add(
                HardwareProfile(source=source, verified=verified, **row_spec)
            )
            added += 1
    if added:
        db.session.commit()
    return added


def save_profile(data: dict[str, Any], source: str, verified: bool) -> Any:
    """Create or update a hardware profile from user/lookup data.

    Only fields present (and non-null) in ``data`` are written, so partial
    updates never wipe existing values. Raises :class:`HardwareEnrichError`
    when no name is given.
    """
    from database import db
    from models import HardwareProfile

    name = (data.get("name") or "").strip()
    if not name:
        raise HardwareEnrichError("name is required")

    row = HardwareProfile.query.filter_by(name=name).first()
    if row is None:
        row = HardwareProfile(name=name)
        db.session.add(row)
    for field in PROFILE_FIELDS:
        if field in data and data[field] is not None:
            setattr(row, field, data[field])
    row.source = source
    row.verified = verified
    db.session.commit()
    return row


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


def web_search_hardware(query: str, timeout: int = 15, max_results: int = 3) -> list[dict[str, str]]:
    """Keyless web lookup via the Wikipedia search API. Never raises.

    Returns ``[{"title": ..., "extract": ...}, ...]`` (extracts truncated to
    1500 chars); empty list when offline, blocked, or nothing found.
    """
    url = (
        "https://en.wikipedia.org/w/api.php?action=query&generator=search"
        f"&gsrsearch={urllib.parse.quote(query)}&gsrlimit={max_results}"
        "&prop=extracts&explaintext=1&format=json"
    )
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "inference-benchmark/0.1 (hardware lookup)"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data: dict[str, Any] = json.loads(resp.read().decode())
    except Exception:  # noqa: BLE001 — lookup degrades gracefully offline
        return []
    pages = (data.get("query") or {}).get("pages") or {}
    results: list[dict[str, str]] = []
    for page in sorted(pages.values(), key=lambda p: p.get("index", 99)):
        extract = (page.get("extract") or "").strip()
        if extract:
            results.append({"title": page.get("title", ""), "extract": extract[:1500]})
    return results


def enrich_from_llm(
    hardware_name: str,
    llm_url: str,
    model: str,
    provider: str = "openai",
    api_key: str | None = None,
    timeout: int = 60,
    context: str = "",
) -> dict[str, Any]:
    """Ask an LLM endpoint for a hardware profile; validate and return it.

    Works with OpenAI-compatible and Anthropic endpoints (non-streaming).
    ``context`` (e.g. web-search excerpts) is included in the prompt to ground
    the answer. Raises :class:`HardwareEnrichError` on transport failure,
    unparseable output, or schema-invalid data.
    """
    import jsonschema

    prompt = f"Describe the hardware: {hardware_name}"
    if context:
        prompt += (
            "\n\nReference material from the web (may be incomplete; prefer it "
            f"over your own knowledge, fill gaps from it):\n{context}"
        )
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
            "max_tokens": 700,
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


def lookup_smart(
    name: str,
    llm_url: str | None = None,
    model: str | None = None,
    provider: str = "openai",
    api_key: str | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    """Web-first hardware lookup.

    Always attempts the keyless web search; when an LLM endpoint is supplied,
    grounds it through :func:`enrich_from_llm` and returns a schema-validated
    draft. Never raises — LLM failures surface in ``draft_error`` so the web
    findings are still returned.
    """
    snippets = web_search_hardware(name)
    result: dict[str, Any] = {
        "query": name,
        "snippets": snippets,
        "draft": None,
        "draft_source": None,
        "draft_error": None,
    }
    if llm_url and model:
        context = "\n\n".join(
            f"--- {s['title']} ---\n{s['extract']}" for s in snippets
        )
        try:
            draft = enrich_from_llm(
                name,
                llm_url,
                model,
                provider=provider,
                api_key=api_key,
                timeout=timeout,
                context=context,
            )
            result["draft"] = draft
            result["draft_source"] = "web+llm" if snippets else "llm"
        except HardwareEnrichError as exc:
            result["draft_error"] = str(exc)
    return result
