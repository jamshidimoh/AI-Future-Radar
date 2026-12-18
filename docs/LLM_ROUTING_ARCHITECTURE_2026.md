# AI Future Radar LLM Routing Architecture

Last reviewed: 2026-12-18

## Purpose

The LLM layer is a constrained reliability subsystem, not an editorial authority. The editorial pipeline determines which stories deserve publication. The LLM layer transforms source evidence into Persian structured drafts and performs bounded repair. It cannot waive relevance, provenance, source quality, duplicate, language, importance or publication gates.

## Runtime sequence

```text
Version-controlled free-model registry
        |
        v
Provider credential and free-plan gates
        |
        v
Runtime model catalog/capability refresh
        |
        v
Free/chat/JSON capability filter
        |
        v
Persisted provider/model health and quota state
        |
        v
Deterministic priority queue
        |
        v
Bounded LLM calls and bounded repair
        |
        v
Deterministic language/value/grounding gates
        |
        v
Final editorial policy and Telegram delivery
```

## Source of truth and active providers

Production priority and explicit free-model eligibility are stored in `config/free_model_registry.yaml`. The registry refresh may confirm model availability, update capabilities or disable unavailable entries. It must not silently replace the canonical priority with an arbitrary catalog result.

The live production chain observed in run #1754 (2026-12-18) successfully used:
- Groq Free: `openai/gpt-oss-120b` and `openai/gpt-oss-20b`;
- Cloudflare Workers AI Free through the direct Radar adapter: Llama 3.3 70B Fast and Llama 3.1 8B Fast.

OpenRouter remains a quota-guarded fallback limited to explicit `:free` model IDs. The exact model ordering is intentionally not hard-coded here because the canonical YAML and scheduled free-model registry refresh are authoritative.

Cloudflare is not provisioned as an OmniRoute provider in the current workflow. It is called through the direct adapter and is separately guarded by `CLOUDFLARE_FREE_TIER_CONFIRMED`, token and account ID. Groq's direct adapter is similarly gated by `GROQ_FREE_TIER_CONFIRMED`. Optional SambaNova and API.Airforce OmniRoute entries remain disabled unless their own free-plan confirmation flags are explicitly enabled.

Gemini and Ollama are not part of the hosted production route. Local Ollama/Hermes is a separate user-operated environment and is not a production fallback.

## Capability and structured output

Structured JSON is a capability, not a transport assumption. Models that support OpenAI-style `response_format` receive native JSON enforcement. Models that support structured text but not `response_format` receive a strict JSON prompt without the unsupported parameter. The final parser and deterministic editorial gates remain authoritative.

## Failure and quota policy

- Authentication failures disable the affected provider family for the current process.
- Model permission/unavailability errors are model-scoped.
- Groq quota errors are model-scoped; one model's exhaustion must not disable sibling models.
- Cloudflare Workers AI daily free-allocation errors are account-scoped and remain blocked until the UTC reset.
- OpenRouter's daily free allowance is account/key-scoped. The direct route checks the provider's remaining counter, enforces a local RPM ceiling and fails closed when the counter cannot be read.
- Temporary shared-pool 429s are distinguished from provider-account quota exhaustion.
- Timeouts and transient 5xx errors receive only bounded retry/fallback attempts.

The persistent health updater parses ordered success/failure/quota events from the production log. A later successful event can clear a prior model cooldown; a later quota event must remain authoritative. Remote/local health-state merging must never revive an older cooldown after a later successful probe.

## Operational anti-burst controls

Provider calls use bounded concurrency, request timeouts and retry budgets. This protects free-tier RPM/TPM/TPD limits and reduces avoidable 429 cascades. The production workflow refreshes mutable state separately from the pinned application-code checkout.

## What a successful workflow means

A green CI run proves code and deterministic policy tests passed; it does not prove that the production LLM route or Telegram delivery worked. Runtime evidence must distinguish provider validation, successful model calls, editorial rejection, publication policy and confirmed Telegram delivery. A zero-publication run is acceptable only when no valid candidate existed; selected candidates lost to provider or QA failures must not be relabelled as “no candidate”.
