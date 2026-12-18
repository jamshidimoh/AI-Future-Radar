# Free-tier LLM routing policy

This project must not silently move to a paid inference tier. The production route is limited to provider/model entries explicitly admitted by the free-model registry and to credentials whose free-plan conditions have been confirmed.

## Current production route

- **Groq Free:** The direct production adapter is enabled only when `GROQ_FREE_TIER_CONFIRMED=1`. The account must remain on the Free plan without a payment method attached. Runtime limits are model-specific; a quota failure for one model must not disable sibling models. The latest completed production run (#1754, 2026-12-18) successfully used Groq GPT-OSS 120B and 20B.
- **Cloudflare Workers AI Free:** This is a direct Radar adapter, not an OmniRoute provider. It is enabled only when `CLOUDFLARE_FREE_TIER_CONFIRMED=1`, with both `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` supplied. Keep the account on Workers Free and do not add prepaid AI Gateway credits or upgrade to Workers Paid. The runtime treats the documented Workers AI daily allocation as account-scoped and stops sibling-model retries when that quota is exhausted. The latest completed production run used the 70B and 8B fast models.
- **OpenRouter Free:** OpenRouter remains available as a fallback, but the direct Radar route admits only model IDs ending in `:free`. It reads `free_model_daily_requests.remaining` from `GET /api/v1/key`, reserves calls locally, applies the 20 RPM guard and fails closed if quota telemetry is unavailable. The daily allowance is account/key scoped; failed requests can consume it.
- **SambaNova Free and API.Airforce Free:** These are optional OmniRoute integrations, disabled unless their explicit confirmation variables are set. Do not enable them unless the account's no-payment-method / zero-PayGo conditions have been checked directly.
- **NaraRouter and KiraAI:** Not part of the dependable active fallback pool while account-linking or wallet conditions remain unresolved. A stored key is not proof of free eligibility.
- **Hugging Face:** Monthly credits are not treated as a guaranteed recurring hard-stop free allowance, so it is not a normal production fallback.
- **Gemini and Ollama:** Neither is part of the hosted production model chain. Local Ollama/Hermes installations are separate from the GitHub Actions production service.

The exact model list and priority are not duplicated in this document. The version-controlled source of truth is `config/free_model_registry.yaml`; runtime capability and health checks may disable entries but must not silently promote an unverified paid model.

## Latest production evidence — 2026-12-18

Production run #1756 did not meet the publication contract: 3 of 12 selected items were sent, and acceptance failed because the `mind_cognition` mission target remained unmet after three recovery attempts.

The run's provider evidence changes the operational status above:

- Cloudflare Workers AI initially returned successful inference responses, then returned HTTP 429 with the exact message that the daily free allocation of 10,000 Neurons had been used. Treat the Cloudflare account as exhausted until its UTC reset; do not retry sibling models or interpret a model-specific cooldown as available account quota.
- The production log showed the Cloudflare quota event being recorded with `scope=model`. The editorial-audit branch now expands quota classification to recognize the exact daily-neuron-allocation wording and adds a regression test for provider-wide cooldown. This code change is pending automated test verification.
- During the same run, OmniRoute's Groq and OpenRouter model-catalog synchronization returned HTTP 401 despite credential variables being present. The catalog was empty and OmniRoute fell back to the direct Radar route. These integrations must not be counted as healthy fallback capacity until an authenticated model-list/inference smoke test succeeds.
- No evidence from run #1756 demonstrates a successful Groq or OpenRouter inference call. Earlier success in run #1754 is historical evidence, not proof of current availability.

Do not solve this incident by enabling a paid tier, adding a new account, or creating a new API key. First verify the existing credentials and free-plan confirmation variables. If they cannot be verified, keep those providers disabled and reduce model-call volume rather than weakening editorial quality gates.

## Fail-closed rules

- No model may be used unless the registry marks it free and its provider family is enabled.
- OpenRouter direct requests must use explicit `:free` IDs and pass the live quota check.
- Provider-specific daily or account-wide quota errors must persist until the provider's actual reset; a short retry must not bypass a daily cap.
- Model-specific limits must not disable unrelated models from the same provider.
- Missing credentials, uncertain account billing status, unavailable quota telemetry or unverified free-plan conditions mean skip/fallback, never permission to spend.
- No new paid API, provider account, subscription or API key is required by the editorial improvements in this audit.

## GitHub Actions variables

Set these only after verifying the corresponding account directly:

| Variable | Required condition |
|---|---|
| `GROQ_FREE_TIER_CONFIRMED` | Groq Free plan; no payment method attached |
| `CLOUDFLARE_FREE_TIER_CONFIRMED` | Workers Free plan; no paid AI credits/upgrade |
| `SAMBANOVA_FREE_TIER_CONFIRMED` | SambaNova Free eligibility verified |
| `API_AIRFORCE_FREE_TIER_CONFIRMED` | API.Airforce Free plan and zero PayGo balance |

The API keys remain repository Actions secrets. A variable set to `0` or absent must keep that provider disabled.

## Official references

- OpenRouter free models: https://openrouter.ai/collections/free-models/
- OpenRouter key quota endpoint: https://openrouter.ai/docs/api-reference/api-keys/get-current-key
- Groq rate limits: https://console.groq.com/docs/rate-limits
- Groq billing: https://console.groq.com/docs/billing-faqs
- Cloudflare Workers AI pricing: https://developers.cloudflare.com/workers-ai/platform/pricing/
- Cloudflare Workers AI REST API: https://developers.cloudflare.com/workers-ai/get-started/rest-api/
- SambaNova rate limits: https://docs.sambanova.ai/docs/en/models/rate-limits
- API.Airforce billing: https://api.airforce/docs/billing/
