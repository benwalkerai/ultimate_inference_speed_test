"""Built-in workload profiles for benchmarking.

Each workload represents a type of inference work with a distinct
input/output profile. Together they stress different parts of the
model + hardware stack:

- chat / prose-short:   baseline latency probes (small prefill, small decode)
- prose-long, code-*:   decode-heavy (memory-bandwidth bound)
- summarize:            prefill-heavy (compute bound, long input short output)
- reasoning:            step-by-step generation (long decode, latency sensitive)
- structured:           JSON-mode conformance groundwork

``expected_output_tokens`` is a rough estimate used for UI display and
for normalising cross-workload comparisons; it is not enforced.
"""

from __future__ import annotations

CATEGORIES = ("chat", "prose", "code", "reasoning", "summarization", "structured", "context")


def _long_context_prompt() -> str:
    """~10k-token input: repeated reference sections + a short-answer question.

    Production traffic is prompt-dominated; this profile measures prefill
    throughput and TTFT at realistic context sizes (8k-32k in / ~256 out).
    """
    filler = (
        "Section notes: The inference serving stack comprises a model runtime, a "
        "request scheduler, a key-value cache manager, and a streaming response "
        "layer. Each component contributes measurable latency and throughput "
        "characteristics under concurrent load, and their interaction determines "
        "the operating point an endpoint can sustain. Operators track time to "
        "first token for interactive sessions and inter-token latency for "
        "streaming smoothness, while batch schedulers trade those against "
        "aggregate throughput. Prefix caching changes the economics of repeated "
        "contexts: a warm cache converts prefill work into a cache lookup. "
    )
    body = filler * 250  # ~7.5k words ≈ 10k tokens
    return (
        "You are given a technical reference document. Read it carefully.\n\n"
        f"{body}\n\n"
        "Question: In at most two sentences, list the four components of the "
        "inference serving stack named in the document."
    )


# Sonnet-style shared prefix: identical across requests within a run, so after
# the first request the serving stack's prefix/KV cache can serve the bulk of
# the prefill. Profiling-window TTFT here reflects cache-warm behaviour.
_SHARED_PREFIX = (
    "Reference document (shared across all requests): Distributed inference "
    "systems schedule requests across accelerators using continuous batching. "
    "A scheduler maintains a waiting queue and a running batch; when a slot "
    "frees, the highest-priority waiting request joins the running batch "
    "without waiting for the rest of the batch to finish. Key-value cache "
    "memory is the dominant constraint on batch size: each token in the "
    "context consumes cache proportional to the model's layer count and head "
    "dimension. Prefix caching reuses cache blocks for identical prompt "
    "prefixes, turning repeated-context prefill into a lookup. Quantisation "
    "(e.g. INT8, FP8, INT4) reduces cache and weight memory, raising the "
    "achievable batch size and throughput at some quality cost. Tensor "
    "parallelism splits a model across accelerators within a node; pipeline "
    "parallelism splits layers across nodes. Time to first token is dominated "
    "by prefill compute and queueing; inter-token latency is dominated by "
    "decode memory bandwidth. Goodput — requests per second meeting latency "
    "objectives — is the operationally meaningful capacity measure, and can "
    "differ sharply from raw throughput when the system is pushed past its "
    "latency knee. "
) * 12  # ~1.8k words ≈ 2.4k tokens of shared prefix


BUILTIN_WORKLOADS: list[dict] = [
    {
        "name": "chat-quick",
        "category": "chat",
        "description": "One-line factual question. Baseline round-trip latency probe.",
        "prompt": "In one sentence: what is the capital of Australia?",
        "expected_output_tokens": 25,
    },
    {
        "name": "prose-explain",
        "category": "prose",
        "description": "Short explanatory writing (~2 paragraphs). Tests coherent generation.",
        "prompt": (
            "Explain how photosynthesis works as if to a curious 12-year-old. "
            "Write two paragraphs."
        ),
        "expected_output_tokens": 200,
    },
    {
        "name": "prose-essay",
        "category": "prose",
        "description": "Long-form structured essay (~600 words). Decode-heavy throughput test.",
        "prompt": (
            "Write a structured essay of about 600 words on how the printing press "
            "changed European society. Include an introduction, two body paragraphs, "
            "and a conclusion."
        ),
        "expected_output_tokens": 800,
    },
    {
        "name": "code-function",
        "category": "code",
        "description": "Algorithm implementation with type hints, docstring, examples.",
        "prompt": (
            "Write a Python function merge_intervals(intervals) that takes a list of "
            "[start, end] pairs and returns the list with overlapping intervals merged. "
            "Include type hints, a docstring, and three example usages under an "
            "if __name__ == '__main__' block."
        ),
        "expected_output_tokens": 300,
    },
    {
        "name": "code-debug",
        "category": "code",
        "description": "Find and fix a bug in given code, then explain the fix.",
        "prompt": (
            "The following Python function is supposed to return the k-th largest "
            "element of a list, but it has a bug. Explain the bug in one sentence, "
            "then provide the corrected function.\n\n"
            "def kth_largest(nums, k):\n"
            "    nums.sort()\n"
            "    return nums[k - 1]\n"
        ),
        "expected_output_tokens": 200,
    },
    {
        "name": "reasoning-math",
        "category": "reasoning",
        "description": "Multi-step word problem requiring shown work.",
        "prompt": (
            "A warehouse has 1,248 pallets. Each truck carries 26 pallets and makes "
            "4 trips per day. How many full days are needed to move 85% of the "
            "pallets? Show your work step by step."
        ),
        "expected_output_tokens": 250,
    },
    {
        "name": "summarize",
        "category": "summarization",
        "description": "Long input (~450 tokens) condensed to 3 bullets. Prefill-heavy.",
        "prompt": (
            "Summarize the following passage in exactly three bullet points.\n\n"
            "The history of longitudinal transportation in Europe is closely tied to "
            "the development of road engineering and the economics of trade. Roman "
            "roads, built over two thousand years ago, were engineered to last "
            "centuries, with layered stone foundations that allowed heavy wagons to "
            "travel long distances in relatively little time. After the fall of the "
            "Western Roman Empire, much of that infrastructure deteriorated, and "
            "long-distance trade contracted around regional manors. The medieval "
            "revival of trade in the High Middle Ages kindled demand for better "
            "roads, bridges, and canals. By the early modern period, chartered road "
            "trusts began maintaining turnpikes, charging users to cover repair "
            "costs, and the industrial revolution later layered onto that pressure with "
            "dramally higher freight volumes. Each era's transportation network "
            "reflected not only engineering knowledge but also the political and "
            "economic structures that financed it."
        ),
        "expected_output_tokens": 100,
    },
    {
        "name": "extract-json",
        "category": "structured",
        "description": "Extract sentiment/topic/urgency from text as strict JSON.",
        "prompt": (
            "Extract information from the following customer feedback and respond "
            "with ONLY a JSON object with keys \"sentiment\" (positive, negative, or "
            "neutral), \"topic\" (one word), and \"urgency\" (high, medium, or low).\n\n"
            "Feedback: 'I've been charged twice for my subscription this month and "
            "nobody has responded to my emails. I need this resolved before my "
            "renewal date or I'm cancelling entirely.'\n\n"
            "Respond with only the JSON."
        ),
        "expected_output_tokens": 50,
    },
    {
        "name": "long-context",
        "category": "context",
        "description": (
            "Input-heavy profile (~10k tokens in / ~256 out). Measures prefill "
            "throughput and TTFT at production-like context sizes."
        ),
        "prompt": _long_context_prompt(),
        "expected_output_tokens": 256,
    },
    {
        "name": "shared-prefix",
        "category": "context",
        "description": (
            "Sonnet-style shared prefix (~2.4k tokens identical across requests) "
            "with a short question. After warmup, TTFT reflects prefix-cache-hit "
            "behaviour."
        ),
        "prompt": (
            f"{_SHARED_PREFIX}\n\n"
            "Question: In one sentence, what does continuous batching allow a "
            "scheduler to do when a batch slot frees?"
        ),
        "expected_output_tokens": 60,
    },
]

# Standard probe prompt used by the weekly report's LLM judge to collect
# comparable sample outputs from every endpoint.
JUDGE_PROBE_PROMPT = (
    "Write a short poem (4-8 lines) about a database server that has been running "
    "for ten years without a restart. Make it technically accurate and genuinely "
    "charming."
)
