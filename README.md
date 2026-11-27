# Budget Router

A drop-in, OpenAI-compatible proxy that sends every LLM request to **Muse Ember** first. It escalates to a larger Muse model only when Ember's answer fails a check. A live dashboard shows the dollars saved on each request.

> Status: **M0 (verify upstream) in progress.** See [SPEC.md](SPEC.md) for the full build plan.

## M0 findings (checked 2026-11-26 from Meta's official docs)

| | Value | Source |
|---|---|---|
| Base URL | `https://api.meta.ai/v1` | https://dev.meta.ai/docs/quickstart |
| Auth | `Authorization: Bearer <key>` | quickstart |
| Ember model ID | `muse-ember-1.0` | https://dev.meta.ai/docs/models |
| Escalation model ID | `muse-spark-1.3` (recommended Spark version) | https://dev.meta.ai/docs/models |
| Ember price / 1M tokens | $0.10 in · $0.004 cached in · $0.50 out (≤200K input) | https://dev.meta.ai/docs/pricing-rate-limits |
| Ember long-context | $0.30 / $0.012 / $1.50, applied to the **whole** request when input > 200K | same |
| Spark 1.3 price / 1M tokens | $1.25 in · $0.15 cached in · $4.25 out, no long-context premium | same |
| Rate limits | 3,000 RPM / 4M TPM per team per model | same |

Live confirmation via `GET /models` and one real Ember completion: **pending the API key.**

Run the verify script:

```
cp .env.example .env   # then set META_API_KEY
uv run --python 3.12 --with httpx --with pyyaml scripts/verify_upstream.py
```

### API behaviour that shapes the design
- **Ember is a reasoning model and defaults to `reasoning_effort: "max"`.** Reasoning tokens are billed as output, so the budget guard's output estimate has to allow for them. Clients can pass `reasoning_effort` through.
- `n > 1` returns HTTP 400, and `stop` and `logprobs` are not supported. The router passes fields through and leaves the upstream 400 as is.
- Cached tokens are reported in `usage.prompt_tokens_details.cached_tokens`. Prefix caching is automatic.
- Streaming usage needs `stream_options: {"include_usage": true}`. The router always sets it upstream so streamed calls are costed from real usage.
- `response_format: json_schema` is supported, with constrained decoding.

## Spend so far
Calls made before the server ledger existed are logged to `data/precursor_calls.jsonl` and imported into the ledger at M1.
