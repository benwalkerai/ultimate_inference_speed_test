"""Conformance checks: did the model actually produce what we asked for?

Complements the performance metrics. Where TTFT/decode-tok/s tell you how
*fast* an endpoint is, conformance tells you whether it is *usable* for
structured-output and tool-calling workloads — the things real AI engineers
need to know before deploying a model behind an agent or an API.

All checks are deterministic (no LLM judge): JSON validity, JSON-schema
matching, tool selection, tool-argument validation, and simple format
constraints (regex, substrings, word counts, bullet counts).

Built-in suites in :data:`CONFORMANCE_SUITES` pair a prompt (+ optional
tools) with a list of checks. Run one via ``POST /api/run-benchmark`` with
``"suite": "<name>"`` or the CLI ``--suite`` option.
"""

from __future__ import annotations

import json
import re
from typing import Any

try:
    import jsonschema
except ImportError:  # pragma: no cover - dependency is declared in pyproject
    jsonschema = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def strip_code_fences(text: str | None) -> str:
    """Extract JSON-like content from markdown code fences if present."""
    if not text:
        return ""
    match = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text.strip()


def parse_json(text: str | None) -> Any | None:
    """Best-effort JSON parse; returns None when not valid JSON."""
    if not text:
        return None
    try:
        return json.loads(strip_code_fences(text))
    except (json.JSONDecodeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Check implementation
# ---------------------------------------------------------------------------


def run_check(check: dict[str, Any], detail: dict[str, Any]) -> dict[str, Any]:
    """Run one conformance check against one request's response detail.

    Args:
        check: Check definition, e.g. ``{"name": "valid_json", "kind":
            "json_valid"}``.
        detail: Response detail from the engine: ``content``, ``tool_calls``,
            ``finish_reason``, ``error``.

    Returns:
        ``{"name", "passed", "detail"}`` — detail is a short human-readable
        explanation, most useful when the check failed.
    """
    kind = check.get("kind")
    name = check.get("name", kind)
    content = detail.get("content")
    tool_calls = detail.get("tool_calls") or []
    request_error = detail.get("error")

    if request_error:
        # A failed request cannot conform.
        return {"name": name, "passed": False, "detail": f"request failed: {request_error}"}

    if kind == "json_valid":
        parsed = parse_json(content)
        if parsed is None:
            snippet = (content or "")[:120]
            return {"name": name, "passed": False, "detail": f"not valid JSON: {snippet!r}"}
        return {"name": name, "passed": True, "detail": "valid JSON"}

    if kind == "json_schema":
        parsed = parse_json(content)
        if parsed is None:
            return {"name": name, "passed": False, "detail": "content is not valid JSON"}
        if jsonschema is None:  # pragma: no cover
            return {"name": name, "passed": False, "detail": "jsonschema not installed"}
        try:
            jsonschema.validate(parsed, check.get("schema") or {})
        except jsonschema.ValidationError as exc:
            return {"name": name, "passed": False, "detail": f"schema violation: {exc.message}"}
        return {"name": name, "passed": True, "detail": "schema match"}

    if kind == "tool_called":
        expected = check.get("tool_name")
        called = [tc.get("name") for tc in tool_calls if isinstance(tc, dict)]
        if not called:
            return {"name": name, "passed": False, "detail": "no tool call emitted"}
        if expected and expected not in called:
            return {"name": name, "passed": False, "detail": f"called {called}, expected {expected}"}
        return {"name": name, "passed": True, "detail": f"called {expected or called[0]}"}

    if kind == "tool_args_valid":
        if not tool_calls:
            return {"name": name, "passed": False, "detail": "no tool call emitted"}
        tc = tool_calls[0]
        raw_args = tc.get("arguments") or ""
        args = parse_json(raw_args)
        if args is None:
            return {"name": name, "passed": False, "detail": f"arguments not valid JSON: {raw_args[:120]!r}"}
        if jsonschema is None:  # pragma: no cover
            return {"name": name, "passed": False, "detail": "jsonschema not installed"}
        try:
            jsonschema.validate(args, check.get("schema") or {})
        except jsonschema.ValidationError as exc:
            return {"name": name, "passed": False, "detail": f"argument violation: {exc.message}"}
        return {"name": name, "passed": True, "detail": "arguments valid"}

    if kind == "no_tool_call":
        if tool_calls:
            called = [tc.get("name") for tc in tool_calls if isinstance(tc, dict)]
            return {"name": name, "passed": False, "detail": f"unexpected tool call(s): {called}"}
        return {"name": name, "passed": True, "detail": "no tool call"}

    if kind == "regex":
        if not content or not re.search(check.get("pattern", ""), content):
            return {"name": name, "passed": False, "detail": f"pattern {check.get('pattern')!r} not found"}
        return {"name": name, "passed": True, "detail": "pattern found"}

    if kind == "contains":
        if check.get("text", "") not in (content or ""):
            return {"name": name, "passed": False, "detail": f"missing {check.get('text')!r}"}
        return {"name": name, "passed": True, "detail": "found"}

    if kind == "not_contains":
        if check.get("text", "") in (content or ""):
            return {"name": name, "passed": False, "detail": f"contains forbidden {check.get('text')!r}"}
        return {"name": name, "passed": True, "detail": "absent"}

    if kind == "word_count":
        words = len((content or "").split())
        low = check.get("min")
        high = check.get("max")
        ok = (low is None or words >= low) and (high is None or words <= high)
        return {
            "name": name,
            "passed": ok,
            "detail": f"word count {words} (expected {low}–{high})",
        }

    if kind == "bullet_count":
        bullets = len(re.findall(r"^\s*(?:[-*•]|\d+[.)])\s", content or "", re.MULTILINE))
        expected = check.get("count")
        ok = expected is None or bullets == expected
        return {"name": name, "passed": ok, "detail": f"{bullets} bullets (expected {expected})"}

    if kind == "not_truncated":
        if detail.get("finish_reason") == "length":
            return {"name": name, "passed": False, "detail": "response hit max_tokens (finish_reason=length)"}
        return {"name": name, "passed": True, "detail": "not truncated"}

    return {"name": name, "passed": False, "detail": f"unknown check kind {kind!r}"}


def apply_checks(checks: list[dict[str, Any]], request_details: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply a list of checks to a run's per-request response details.

    A request "passes" when *all* checks pass. Returns the aggregate used in
    run summaries:

    ``{"suite_checks", "total", "passed", "failed", "score", "by_check",
    "per_request": [bool, ...]}``
    """
    per_request: list[bool] = []
    per_request_detail: list[list[dict[str, Any]]] = []
    by_check: dict[str, dict[str, int]] = {}
    for detail in request_details:
        detail = dict(detail)
        detail.setdefault("error", None)
        results = [run_check(check, detail) for check in checks]
        ok = all(r["passed"] for r in results)
        per_request.append(ok)
        per_request_detail.append(results)
        for r in results:
            entry = by_check.setdefault(r["name"], {"passed": 0, "total": 0})
            entry["total"] += 1
            if r["passed"]:
                entry["passed"] += 1
    total = len(request_details)
    passed = sum(per_request)
    return {
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "score": (passed / total) if total else 0.0,
        "by_check": by_check,
        "per_request": per_request,
        "per_request_detail": per_request_detail,
    }


# ---------------------------------------------------------------------------
# Built-in suites
# ---------------------------------------------------------------------------

WEATHER_TOOL = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get current weather for a city.",
        "parameters": {
            "type": "object",
            "properties": {
                "city": {"type": "string", "description": "City name, e.g. Paris"},
                "units": {
                    "type": "string",
                    "enum": ["celsius", "fahrenheit"],
                    "description": "Temperature units",
                },
            },
            "required": ["city"],
        },
    },
}

SCHEDULE_TOOL = {
    "type": "function",
    "function": {
        "name": "schedule_meeting",
        "description": "Schedule a meeting with attendees at a time.",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "attendees": {"type": "array", "items": {"type": "string"}},
                "time": {"type": "string", "description": "ISO 8601 datetime"},
            },
            "required": ["title", "attendees", "time"],
        },
    },
}

REVIEW_TEXT = (
    "Review: 'The battery life is decent but the screen cracks easily. "
    "Support was slow to respond and I nearly returned it. Overall a mixed "
    "experience — the camera is excellent though.'"
)

CONFORMANCE_SUITES: list[dict[str, Any]] = [
    {
        "name": "structured-output",
        "label": "Structured output (JSON schema)",
        "description": (
            "Extract structured data from unstructured text. Tests that the "
            "model returns valid JSON matching an exact schema — the basic "
            "requirement for any API or agent pipeline."
        ),
        "prompt": (
            f"{REVIEW_TEXT}\n\n"
            "Extract the review data. Respond with ONLY a valid JSON object "
            "(no markdown, no explanation) with these fields: "
            '"reviewer_sentiment" (string: "positive", "negative", or "mixed"), '
            '"topics" (array of strings, the aspects mentioned), '
            '"would_recommend" (boolean), '
            '"rating_estimate" (integer 1-5).'
        ),
        "tools": None,
        "tool_choice": None,
        "checks": [
            {"name": "valid_json", "kind": "json_valid"},
            {
                "name": "schema_match",
                "kind": "json_schema",
                "schema": {
                    "type": "object",
                    "required": ["reviewer_sentiment", "topics", "would_recommend", "rating_estimate"],
                    "properties": {
                        "reviewer_sentiment": {"type": "string", "enum": ["positive", "negative", "mixed"]},
                        "topics": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                        "would_recommend": {"type": "boolean"},
                        "rating_estimate": {"type": "integer", "minimum": 1, "maximum": 5},
                    },
                },
            },
            {"name": "not_truncated", "kind": "not_truncated"},
        ],
    },
    {
        "name": "tool-calling",
        "label": "Tool calling (function selection + arguments)",
        "description": (
            "Ask a question that requires one specific tool with valid "
            "arguments. Tests correct tool selection AND argument schema "
            "compliance — where weaker models pick the wrong function or "
            "emit malformed arguments."
        ),
        "prompt": (
            "What's the weather like in Paris right now? I need to know if "
            "I should bring an umbrella. Use the available tools."
        ),
        "tools": [WEATHER_TOOL, SCHEDULE_TOOL],
        "tool_choice": "auto",
        "checks": [
            {"name": "correct_tool", "kind": "tool_called", "tool_name": "get_weather"},
            {
                "name": "valid_arguments",
                "kind": "tool_args_valid",
                "schema": {
                    "type": "object",
                    "required": ["city"],
                    "properties": {
                        "city": {"type": "string", "minLength": 1},
                        "units": {"type": "string", "enum": ["celsius", "fahrenheit"]},
                    },
                },
            },
            {"name": "no_hallucinated_tool", "kind": "no_tool_call_or_expected"},  # replaced below
        ],
    },
    {
        "name": "no-tool-call",
        "label": "Negative test (should NOT call tools)",
        "description": (
            "A question that needs no tools, with tools available. Tests "
            "whether the model over-calls tools — a common failure mode that "
            "wastes tokens and breaks agent loops."
        ),
        "prompt": "Write a short poem about autumn leaves. Do not use any tools.",
        "tools": [WEATHER_TOOL, SCHEDULE_TOOL],
        "tool_choice": "auto",
        "checks": [
            {"name": "no_tool_call", "kind": "no_tool_call"},
            {"name": "has_content", "kind": "not_contains", "text": "I cannot"},
            {"name": "word_count", "kind": "word_count", "min": 8, "max": 200},
        ],
    },
    {
        "name": "format-constraints",
        "label": "Format constraints (structure following)",
        "description": (
            "Strict output formatting under instruction: exact bullet count "
            "and length bounds. Tests instruction-following precision, which "
            "degrades under concurrency on some serving stacks."
        ),
        "prompt": (
            "List exactly 3 bullet points (each starting with '-') about why "
            "LLM endpoints should be benchmarked. Use only those 3 bullets, "
            "nothing else — no title, no closing remarks."
        ),
        "tools": None,
        "tool_choice": None,
        "checks": [
            {"name": "three_bullets", "kind": "bullet_count", "count": 3},
            {"name": "bounded_length", "kind": "word_count", "min": 10, "max": 120},
        ],
    },
]

# Fix the placeholder check in tool-calling: only the expected tool should be called.
for _suite in CONFORMANCE_SUITES:
    if _suite["name"] == "tool-calling":
        _suite["checks"] = [c for c in _suite["checks"] if c["kind"] != "no_tool_call_or_expected"]

SUITE_NAMES = [s["name"] for s in CONFORMANCE_SUITES]


def get_suite(name: str) -> dict[str, Any] | None:
    """Look up a built-in conformance suite by name."""
    for suite in CONFORMANCE_SUITES:
        if suite["name"] == name:
            return suite
    return None


def public_suites() -> list[dict[str, Any]]:
    """Suite metadata for the API (without raw check internals)."""
    return [
        {
            "name": s["name"],
            "label": s["label"],
            "description": s["description"],
            "uses_tools": bool(s.get("tools")),
            "checks": [c["name"] for c in s["checks"]],
        }
        for s in CONFORMANCE_SUITES
    ]
