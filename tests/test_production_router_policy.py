import sys
import time
from pathlib import Path

import requests

import src.llm_router_light as router
import src.production_router_policy as policy
from src.production_router_policy import apply

ROOT = Path(__file__).resolve().parents[1]


def _reset(monkeypatch):
    router._DISABLED.clear()
    router._DISABLED_FAMILIES.clear()
    router._MODEL_DISABLED_UNTIL.clear()
    router._MODEL_DISABLED_REASON.clear()
    router._CHAIN_CACHE = None
    router._PRODUCTION_POLICY_APPLIED = False
    router._PRODUCTION_CIRCUIT_BREAKER_INSTALLED = False
    router._PRODUCTION_CIRCUIT_OPEN = False
    policy._OMNIROUTE_CIRCUIT_OPEN = False
    policy._OMNIROUTE_READ_TIMEOUT_STREAK = 0
    policy._OMNIROUTE_CIRCUIT_RETRY_AT = 0.0
    policy._OMNIROUTE_CIRCUIT_FAILURES = 0
    policy._OPENROUTER_FREE_REPORTED_REMAINING = None
    policy._OPENROUTER_FREE_REPORTED_USED = None
    policy._OPENROUTER_FREE_RESERVED = 0
    policy._OPENROUTER_FREE_CACHED_REMAINING = None
    policy._OPENROUTER_FREE_QUOTA_REFRESHED_AT = 0.0
    policy._OPENROUTER_FREE_REQUEST_TIMESTAMPS.clear()
    policy._OPENROUTER_FREE_BLOCKED_UNTIL = 0.0
    policy._OPENROUTER_DISABLED_NAMESPACES.clear()
    monkeypatch.delenv("POLLINATIONS_API_KEY", raising=False)
    monkeypatch.delenv("RADAR_POLLINATIONS_FREE_MODEL", raising=False)
    monkeypatch.delenv("RADAR_ENABLE_GROK_FREE_FALLBACK", raising=False)
    monkeypatch.delenv("RADAR_ENABLE_OPENROUTER_FREE_ROUTER", raising=False)
    monkeypatch.delenv("RADAR_GROK_FREE_MODEL", raising=False)
    monkeypatch.delenv("RADAR_ENABLE_HF_FALLBACK", raising=False)
    monkeypatch.delenv("RADAR_MAX_LLM_ATTEMPTS", raising=False)
    monkeypatch.delenv("RADAR_ROUTER_BUDGET_SECONDS", raising=False)
    monkeypatch.delenv("RADAR_PRODUCTION_MODE", raising=False)
    monkeypatch.delenv("OMNIROUTE_BASE_URL", raising=False)
    monkeypatch.delenv("OMNIROUTE_API_KEY", raising=False)
    monkeypatch.delenv("OMNIROUTE_MODEL", raising=False)
    monkeypatch.delenv("OMNIROUTE_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("NARAROUTER_API_KEY", raising=False)
    monkeypatch.delenv("NARAROUTER_FREE_TIER_CONFIRMED", raising=False)
    monkeypatch.delenv("KIRAAI_API_KEY", raising=False)
    monkeypatch.delenv("KIRAAI_FREE_TRIAL_CONFIRMED", raising=False)
    monkeypatch.delenv("NARAROUTER_API_KEY", raising=False)
    monkeypatch.delenv("NARAROUTER_FREE_TIER_CONFIRMED", raising=False)
    monkeypatch.delenv("KIRAAI_FREE_TRIAL_CONFIRMED", raising=False)
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)




def test_omniroute_structured_output_rejects_malformed_json():
    from src.production_router_policy import _omniroute_structured_json_ok
    assert _omniroute_structured_json_ok('{"title":"ok"}') is True
    assert _omniroute_structured_json_ok("{'title': 'broken'}") is False
    assert _omniroute_structured_json_ok("plain model prose") is False

def test_production_uses_canonical_router_module_and_trust_order(monkeypatch):
    _reset(monkeypatch)
    import src.summarize as summarize
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter")
    apply()
    summarize_names = [name for name, _ in summarize.get_quality_chain()]
    router_names = [name for name, _ in router.get_quality_chain()]
    assert summarize_names == router_names
    assert router_names[0] == "Groq:openai/gpt-oss-120b"
    assert router_names[1].startswith("OpenRouter:")
    assert router_names[2] == "Groq:qwen/qwen3.6-27b"
    assert "Groq:qwen/qwen3.8-27b" not in router_names
    assert "OpenRouter:openai/gpt-oss-20b:free" in router_names
    assert router_names.index("OpenRouter:nvidia/nemotron-3-ultra-550b-a55b:free") < router_names.index("Groq:openai/gpt-oss-20b")
    assert router_names.index("OpenRouter:google/gemma-4-26b-a4b-it:free") < router_names.index("OpenRouter:openai/gpt-oss-20b:free")


def test_production_quota_is_model_scoped_and_sibling_can_failover(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    apply()
    calls = []
    def first_fails(*_args, **_kwargs):
        calls.append("gpt-oss")
        raise router.QuotaExceeded("Groq openai/gpt-oss-120b: HTTP 429")
    def sibling_ok(*_args, **_kwargs):
        calls.append("qwen")
        return '{"title":"ok"}'
    providers = [("Groq:openai/gpt-oss-120b", first_fails), ("Groq:qwen/qwen3.6-27b", sibling_ok)]
    result, provider = router.call_llm_with_fallback("system", "user", providers=providers)
    assert result == '{"title":"ok"}'
    assert provider == "Groq:qwen/qwen3.6-27b"
    assert calls == ["gpt-oss", "qwen"]
    assert "Groq:openai/gpt-oss-120b" in router._DISABLED
    assert "groq" not in router._DISABLED_FAMILIES


def test_production_model_permission_failure_is_model_scoped(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    apply()
    calls = []
    def blocked(*_args, **_kwargs):
        calls.append("blocked")
        raise router.QuotaExceeded("Groq qwen/qwen3.6-27b: HTTP 403 model_permission_blocked_project")
    def sibling_ok(*_args, **_kwargs):
        calls.append("sibling")
        return '{"title":"ok"}'
    providers = [("Groq:qwen/qwen3.6-27b", blocked), ("Groq:openai/gpt-oss-120b", sibling_ok)]
    result, provider = router.call_llm_with_fallback("system", "user", providers=providers)
    assert result == '{"title":"ok"}'
    assert provider == "Groq:openai/gpt-oss-120b"
    assert calls == ["blocked", "sibling"]
    assert "groq" not in router._DISABLED_FAMILIES
    assert "Groq:qwen/qwen3.6-27b" in router._DISABLED


def test_production_auth_failure_remains_family_scoped(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    apply()
    calls = []
    def auth_fail(*_args, **_kwargs):
        calls.append("openrouter")
        raise router.QuotaExceeded("OpenRouter openai/gpt-oss-120b:free: HTTP 401")
    def sibling(*_args, **_kwargs):
        calls.append("sibling")
        return '{"title":"ok"}'
    providers = [("OpenRouter:openai/gpt-oss-120b:free", auth_fail), ("OpenRouter:openai/gpt-oss-20b:free", sibling), ("Groq:qwen/qwen3.6-27b", sibling)]
    result, provider = router.call_llm_with_fallback("system", "user", providers=providers)
    assert result == '{"title":"ok"}'
    assert provider == "Groq:qwen/qwen3.6-27b"
    assert calls == ["openrouter", "sibling"]
    assert "openrouter" in router._DISABLED_FAMILIES


def test_groq_daily_quota_is_model_scoped_and_openrouter_daily_cap_is_key_scoped(monkeypatch):
    _reset(monkeypatch)
    assert not router._provider_quota_is_family_scoped(
        "groq", "quota", "Rate limit reached on tokens per day (TPD): Limit 200000"
    )
    assert not router._provider_quota_is_family_scoped(
        "groq", "quota", "HTTP 429 model rate limit"
    )
    assert router._provider_quota_is_family_scoped(
        "openrouter", "quota", "free-models-per-day daily request cap exhausted"
    )
    assert router._provider_quota_is_family_scoped(
        "openrouter", "quota", "HTTP 429 x-ratelimit-remaining: 0"
    )
    assert not router._provider_quota_is_family_scoped(
        "openrouter", "quota", "free-models-per-minute 20 RPM cap; Retry-After: 60"
    )


def test_quota_state_from_one_request_does_not_starve_sibling_in_next_request(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    apply()
    calls = []
    def quota(*_args, **_kwargs):
        calls.append("quota")
        raise router.QuotaExceeded("Groq qwen/qwen3.6-27b: HTTP 429")
    def ok(*_args, **_kwargs):
        calls.append("ok")
        return '{"title":"ok"}'
    providers = [("Groq:qwen/qwen3.6-27b", quota), ("Groq:openai/gpt-oss-120b", ok)]
    first_result, first_provider = router.call_llm_with_fallback("system", "user", providers=providers)
    second_result, second_provider = router.call_llm_with_fallback("system", "user", providers=providers)
    assert first_result == '{"title":"ok"}'
    assert first_provider == "Groq:openai/gpt-oss-120b"
    assert second_result == '{"title":"ok"}'
    assert second_provider == "Groq:openai/gpt-oss-120b"
    assert calls == ["quota", "ok", "ok"]


def test_production_provider_quota_skips_all_siblings_and_switches_provider(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("RADAR_MAX_LLM_ATTEMPTS", "4")
    apply()
    monkeypatch.setattr(policy, "_openrouter_free_request_allowed", lambda _deployment_id: True)
    calls = []

    class FakeRouter:
        def completion(self, *, model, **_kwargs):
            calls.append(model)
            if model in {"radar-production-1", "radar-production-2"}:
                raise RuntimeError("HTTP 429 account_limit; daily quota exhausted")
            return type(
                "Response",
                (),
                {"choices": [type("Choice", (), {"message": type("Message", (), {"content": '{\"title\":\"ok\"}'})()})()]},
            )()

    deployments = [
        {"model_name": "radar-production-1", "model_info": {"id": "openrouter:model-a:free"}},
        {"model_name": "radar-production-2", "model_info": {"id": "openrouter:model-b:free"}},
        {"model_name": "radar-production-3", "model_info": {"id": "groq:model-c"}},
    ]
    monkeypatch.setattr(router, "_get_litellm_router", lambda: FakeRouter())
    monkeypatch.setattr(router, "_litellm_model_list", lambda: deployments)
    result, provider = router._call_litellm("system", "user")
    assert result == '{"title":"ok"}'
    assert provider == "groq:model-c"
    assert calls == ["radar-production-1", "radar-production-3"]
    assert "openrouter" in router._DISABLED_FAMILIES


def test_groq_tpd_quota_disables_only_the_exhausted_model(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter")
    monkeypatch.setenv("RADAR_MAX_LLM_ATTEMPTS", "4")
    apply()
    calls = []

    class FakeRouter:
        def completion(self, *, model, **_kwargs):
            calls.append(model)
            if model == "radar-production-1":
                raise RuntimeError(
                    "Groq RateLimitError: Rate limit reached on tokens per day (TPD): "
                    "Limit 200000, Used 199542, Requested 1980"
                )
            return type(
                "Response",
                (),
                {"choices": [type("Choice", (), {"message": type("Message", (), {"content": '{"title":"ok"}'})()})()]},
            )()

    deployments = [
        {"model_name": "radar-production-1", "model_info": {"id": "groq:model-a"}},
        {"model_name": "radar-production-2", "model_info": {"id": "groq:model-b"}},
        {"model_name": "radar-production-3", "model_info": {"id": "openrouter:model-c:free"}},
    ]
    monkeypatch.setattr(router, "_get_litellm_router", lambda: FakeRouter())
    monkeypatch.setattr(router, "_litellm_model_list", lambda: deployments)
    monkeypatch.setattr(policy, "_openrouter_free_request_allowed", lambda _deployment_id: True)

    result, provider = router._call_litellm("system", "user")

    assert result == '{"title":"ok"}'
    assert provider == "groq:model-b"
    assert calls == ["radar-production-1", "radar-production-2"]
    assert "groq" not in router._DISABLED_FAMILIES
    assert "groq:model-a" in router._DISABLED
    assert router._MODEL_DISABLED_UNTIL["groq:model-a"] > time.monotonic()


def test_production_model_429_does_not_disable_provider(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    apply()

    class FakeRouter:
        def completion(self, *, model, **_kwargs):
            calls.append(model)
            if model == "radar-production-1":
                raise RuntimeError("HTTP 429 model rate limit")
            return type(
                "Response",
                (),
                {"choices": [type("Choice", (), {"message": type("Message", (), {"content": '{\"title\":\"ok\"}'})()})()]},
            )()

    calls = []
    deployments = [
        {"model_name": "radar-production-1", "model_info": {"id": "groq:model-a"}},
        {"model_name": "radar-production-2", "model_info": {"id": "groq:model-b"}},
    ]
    monkeypatch.setattr(router, "_get_litellm_router", lambda: FakeRouter())
    monkeypatch.setattr(router, "_litellm_model_list", lambda: deployments)
    result, provider = router._call_litellm("system", "user")
    assert result == '{"title":"ok"}'
    assert provider == "groq:model-b"
    assert calls == ["radar-production-1", "radar-production-2"]
    assert "groq" not in router._DISABLED_FAMILIES


def test_production_openrouter_upstream_shared_pool_is_model_scoped(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("RADAR_MAX_LLM_ATTEMPTS", "4")
    apply()
    monkeypatch.setattr(policy, "_openrouter_free_request_allowed", lambda _deployment_id: True)
    calls = []

    class FakeRouter:
        def completion(self, *, model, **_kwargs):
            calls.append(model)
            if model == "radar-production-1":
                raise RuntimeError("HTTP 429 upstream_provider_shared_pool")
            return type(
                "Response",
                (),
                {"choices": [type("Choice", (), {"message": type("Message", (), {"content": '{\"title\":\"ok\"}'})()})()]},
            )()

    deployments = [
        {"model_name": "radar-production-1", "model_info": {"id": "openrouter:model-a:free"}},
        {"model_name": "radar-production-2", "model_info": {"id": "openrouter:model-b:free"}},
        {"model_name": "radar-production-3", "model_info": {"id": "groq:model-c"}},
    ]
    monkeypatch.setattr(router, "_get_litellm_router", lambda: FakeRouter())
    monkeypatch.setattr(router, "_litellm_model_list", lambda: deployments)
    result, provider = router._call_litellm("system", "user")
    assert result == '{"title":"ok"}'
    assert provider == "openrouter:model-b:free"
    assert calls == ["radar-production-1", "radar-production-2"]
    assert "openrouter" not in router._DISABLED_FAMILIES
    assert "openrouter:model-a:free" in router._DISABLED


def test_kira_wallet_error_does_not_disable_kira_family(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("KIRAAI_API_KEY", "test-kira")
    monkeypatch.setenv("KIRAAI_FREE_TRIAL_CONFIRMED", "1")
    apply()
    calls = []

    class FakeRouter:
        def completion(self, *, model, **_kwargs):
            calls.append(model)
            if model == "radar-production-1":
                raise RuntimeError("Insufficient VND wallet balance (0 VND remaining)")
            return type(
                "Response",
                (),
                {"choices": [type("Choice", (), {"message": type("Message", (), {"content": '{\"title\":\"ok\"}'})()})()]},
            )()

    deployments = [
        {"model_name": "radar-production-1", "model_info": {"id": "kiraai:model-a"}},
        {"model_name": "radar-production-2", "model_info": {"id": "kiraai:model-b"}},
    ]
    monkeypatch.setattr(router, "_get_litellm_router", lambda: FakeRouter())
    monkeypatch.setattr(router, "_litellm_model_list", lambda: deployments)
    result, provider = router._call_litellm("system", "user")
    assert result is None
    assert provider is None
    assert calls == ["radar-production-1"]
    assert "kiraai" in router._DISABLED_FAMILIES


def test_huggingface_is_last_resort_emergency_lane(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("KIRAAI_API_KEY", "test-kira")
    monkeypatch.setenv("HF_TOKEN", "test-hf")
    monkeypatch.setenv("RADAR_ENABLE_HF_FALLBACK", "1")
    monkeypatch.setenv("RADAR_MAX_LLM_ATTEMPTS", "1")
    apply()

    class FakeRouter:
        def completion(self, **_kwargs):
            raise RuntimeError("HTTP 503 temporary")

    monkeypatch.setattr(router, "_get_litellm_router", lambda: FakeRouter())
    monkeypatch.setattr(router, "_litellm_model_list", lambda: [{"model_name": "radar-production-1", "model_info": {"id": "kiraai:model-a"}}])
    monkeypatch.setattr(router, "_huggingface", lambda *_args, **_kwargs: '{"title":"hf"}')

    result, provider = router._call_litellm("system", "user")
    assert result == '{"title":"hf"}'
    assert provider == "HuggingFace"


def test_production_attempt_budget_is_hard_capped(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("RADAR_MAX_LLM_ATTEMPTS", "2")
    apply()

    class FakeRouter:
        def completion(self, **_kwargs):
            calls.append(1)
            raise RuntimeError("HTTP 503 temporary")

    calls = []
    deployments = [
        {"model_name": f"radar-production-{i}", "model_info": {"id": f"groq:model-{i}"}}
        for i in range(1, 6)
    ]
    monkeypatch.setattr(router, "_get_litellm_router", lambda: FakeRouter())
    monkeypatch.setattr(router, "_litellm_model_list", lambda: deployments)
    result, provider = router._call_litellm("system", "user")
    assert result is None
    assert provider is None
    assert len(calls) == 2


def test_production_mode_routes_canonical_chain_through_guarded_circuit(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("RADAR_PRODUCTION_MODE", "1")
    router._PRODUCTION_CIRCUIT_BREAKER_INSTALLED = True
    calls = []

    def guarded(system_prompt, user_content):
        calls.append((system_prompt, user_content))
        return '{"title":"production-circuit"}', "groq:model-a"

    monkeypatch.setattr(router, "_call_litellm", guarded)
    providers = router.ProductionQualityChain([
        ("Groq:model-a", lambda *_args, **_kwargs: '{"title":"should-not-run"}')
    ])
    result, provider = router.call_llm_with_fallback("system", "user", providers=providers)
    assert result == '{"title":"production-circuit"}'
    assert provider == "groq:model-a"
    assert calls == [("system", "user")]


def test_persisted_recoverable_health_is_not_bypassed_before_reset(monkeypatch):
    monkeypatch.setenv("RADAR_PRODUCTION_MODE", "1")
    monkeypatch.setattr(policy, "_load_health", lambda: {
        "models": {
            "groq:model-a": {
                "disabled_until": 4102444800,
                "last_error": "rate_limit",
            }
        },
        "providers": {},
    })
    assert policy._persistently_unavailable("groq:model-a") is True
    assert policy._persistently_unavailable("groq:model-a", recovery_probe=True) is True



def test_persisted_blocked_health_rejects_half_open_probe(monkeypatch):
    import src.production_router_policy as policy

    monkeypatch.setenv("RADAR_PRODUCTION_MODE", "1")
    monkeypatch.setattr(policy, "_load_health", lambda: {
        "models": {
            "groq:model-a": {
                "disabled_until": 4102444800,
                "last_error": "auth",
            }
        },
        "providers": {},
    })
    assert policy._persistently_unavailable("groq:model-a", recovery_probe=True) is True


def test_persisted_rate_limit_is_available_after_exact_reset(monkeypatch):
    monkeypatch.setenv("RADAR_PRODUCTION_MODE", "1")
    monkeypatch.setattr(policy, "_load_health", lambda: {
        "models": {
            "groq:model-a": {
                "disabled_until": time.time() - 1,
                "last_error": "rate_limit",
            }
        },
        "providers": {},
    })
    assert policy._persistently_unavailable("groq:model-a") is False


def test_production_launcher_does_not_activate_router_on_import(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.delenv("RADAR_PRODUCTION_MODE", raising=False)
    sys.modules.pop("scripts.production_with_ranking_audit", None)
    assert router._PRODUCTION_POLICY_APPLIED is False


def test_production_launcher_activates_router_when_production_mode_is_enabled(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("RADAR_PRODUCTION_MODE", "1")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    sys.modules.pop("scripts.production_with_ranking_audit", None)
    import scripts.production_with_ranking_audit  # noqa: F401
    assert router._PRODUCTION_POLICY_APPLIED is True


def test_rate_limit_retry_respects_provider_delay(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    apply()
    calls = []
    class FakeRouter:
        def completion(self, **_kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("GroqException: rate limit; Please try again in 4.2s")
            return type(
                "Response",
                (),
                {"choices": [type("Choice", (), {"message": type("Message", (), {"content": '{"title":"ok"}'})()})()]},
            )()
    monkeypatch.setattr(router, "_get_litellm_router", lambda: FakeRouter())
    monkeypatch.setattr(router, "_litellm_model_list", lambda: [
        {"model_name": "radar-production-1", "model_info": {"id": "groq:model-a"}}
    ])
    sleeps = []
    monkeypatch.setattr(time, "sleep", lambda value: sleeps.append(value))
    result, provider = router._call_litellm("system", "user")
    assert result == '{"title":"ok"}'
    assert provider == "groq:model-a"
    assert calls == [1, 1]
    assert sleeps == [4.2]


def test_removed_gemini_and_ollama_cannot_be_emergency_fallbacks(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini")
    monkeypatch.setenv("RADAR_ENABLE_GEMINI_FALLBACK", "1")
    monkeypatch.setenv("RADAR_ENABLE_LOCAL_OLLAMA_FALLBACK", "1")
    apply()
    monkeypatch.setattr(router, "_get_litellm_router", lambda: None)
    monkeypatch.setattr(router, "_litellm_model_list", lambda: [])

    result, provider = router._call_litellm("system", "user")

    assert result is None
    assert provider is None
    assert not hasattr(router, "_gemini")
    assert not hasattr(router, "_ollama_local")
    assert not router._provider_credential_available("Gemini")
    assert not router._provider_credential_available("OllamaLocal:qwen3:1.7b")


def test_omniroute_is_primary_model_selection_layer_when_configured(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("OMNIROUTE_BASE_URL", "http://omniroute:20128/")
    calls = []

    class FakeResponse:
        status_code = 200
        headers = {"X-OmniRoute-Decision": "strategy=smart provider=free-test model=test-model"}

        def json(self):
            return {
                "model": "free-test/test-model",
                "choices": [{"message": {"content": '{"title":"omni"}'}}],
            }

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse()

    monkeypatch.setattr("src.production_router_policy.requests.post", fake_post)
    apply()

    result, provider = router._call_litellm("system", "user")

    assert result == '{"title":"omni"}'
    assert provider == "OmniRoute:free-test/test-model"
    assert calls[0][0] == "http://omniroute:20128/v1/chat/completions"
    assert calls[0][1]["json"]["model"] == "auto/best-free"
    assert calls[0][1]["json"]["stream"] is False


def test_omniroute_failure_falls_back_to_existing_production_chain(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("OMNIROUTE_BASE_URL", "http://omniroute:20128/v1")
    monkeypatch.setenv("RADAR_MAX_LLM_ATTEMPTS", "1")

    def failing_post(*_args, **_kwargs):
        raise RuntimeError("OmniRoute unavailable")

    class FakeRouter:
        def completion(self, *, model, **_kwargs):
            return type(
                "Response",
                (),
                {
                    "model": model,
                    "choices": [
                        type(
                            "Choice",
                            (),
                            {"message": type("Message", (), {"content": '{"title":"fallback"}'})()},
                        )()
                    ],
                },
            )()

    deployments = [
        {"model_name": "radar-production-1", "model_info": {"id": "groq:model-a"}},
    ]
    monkeypatch.setattr("src.production_router_policy.requests.post", failing_post)
    monkeypatch.setattr(router, "_get_litellm_router", lambda: FakeRouter())
    monkeypatch.setattr(router, "_litellm_model_list", lambda: deployments)
    apply()

    result, provider = router._call_litellm("system", "user")

    assert result == '{"title":"fallback"}'
    assert provider == "groq:model-a"


def test_openrouter_free_quota_preflight_reserves_live_remaining_count(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter")
    calls = []

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {
                "data": {
                    "free_model_daily_requests": {
                        "used": 48,
                        "limit": 50,
                        "remaining": 2,
                    }
                }
            }

    def get(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    monkeypatch.setattr(policy.requests, "get", get)

    assert policy._openrouter_free_request_allowed("openrouter:nvidia/test-a:free") is True
    assert policy._openrouter_free_request_allowed("openrouter:google/test-b:free") is True
    assert policy._openrouter_free_request_allowed("openrouter:openai/test-c:free") is False
    assert len(calls) == 1


def test_openrouter_free_quota_preflight_fails_closed_when_counter_unavailable(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter")

    class Response:
        status_code = 503
        text = "temporarily unavailable"

    monkeypatch.setattr(policy.requests, "get", lambda *_args, **_kwargs: Response())

    assert policy._openrouter_free_request_allowed("openrouter:nvidia/test:free") is False
    assert policy._openrouter_free_request_allowed("openrouter:nvidia/test:free") is False


def test_openrouter_free_quota_preflight_rejects_non_free_model_ids(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter")
    calls = []
    monkeypatch.setattr(policy.requests, "get", lambda *args, **kwargs: calls.append(args) or None)

    assert policy._openrouter_free_request_allowed("openrouter:openai/gpt-oss-120b") is False
    assert calls == []


def test_provider_retry_after_parser_supports_seconds_and_compound_durations():
    assert policy._provider_retry_after_seconds("Please try again in 3.4575s") == 3.4575
    assert policy._provider_retry_after_seconds("Retry-After: 120 seconds") == 120
    assert policy._provider_retry_after_seconds("reset in 2m30s") == 150


def test_openrouter_free_quota_preflight_enforces_20_requests_per_minute(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter")

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {
                "data": {
                    "free_model_daily_requests": {
                        "used": 0,
                        "limit": 50,
                        "remaining": 50,
                    }
                }
            }

    monkeypatch.setattr(policy.requests, "get", lambda *_args, **_kwargs: Response())

    for index in range(20):
        assert policy._openrouter_free_request_allowed(
            f"openrouter:provider/model-{index}:free"
        ) is True

    assert policy._openrouter_free_request_allowed("openrouter:provider/model-21:free") is False
    assert len(policy._OPENROUTER_FREE_REQUEST_TIMESTAMPS) == 20


def test_omniroute_upstream_502_enters_short_half_open_cooldown(monkeypatch, capsys):
    _reset(monkeypatch)
    monkeypatch.setenv("OMNIROUTE_BASE_URL", "http://omniroute:20128")
    calls = []

    class Response:
        text = ""

        def __init__(self, status_code):
            self.status_code = status_code
            self.headers = {"X-OmniRoute-Decision": "strategy=auto; provider=groq"}

        @staticmethod
        def json():
            return {
                "model": "openai/gpt-oss-120b",
                "choices": [{"message": {"content": '{"ok": true}'}}],
            }

    def post(*_args, **_kwargs):
        calls.append(True)
        return Response(502 if len(calls) == 1 else 200)

    monkeypatch.setattr(policy.requests, "post", post)

    assert policy._omniroute_call("system", "user") == (None, None)
    assert policy._OMNIROUTE_CIRCUIT_OPEN is True
    assert 1.0 <= policy._OMNIROUTE_CIRCUIT_RETRY_AT - time.monotonic() <= 3.0

    policy._OMNIROUTE_CIRCUIT_RETRY_AT = time.monotonic() - 0.1
    assert policy._omniroute_call("system", "user") == ('{"ok": true}', "Groq:openai/gpt-oss-120b")
    assert policy._OMNIROUTE_CIRCUIT_OPEN is False
    assert policy._OMNIROUTE_CIRCUIT_FAILURES == 0
    output = capsys.readouterr().out
    assert "free_upstream_pool_http_502" in output
    assert "half_open_probe=1" in output


def test_omniroute_transport_timeout_opens_run_scoped_circuit(monkeypatch, capsys):
    _reset(monkeypatch)
    monkeypatch.setenv("OMNIROUTE_BASE_URL", "http://omniroute:20128")
    calls = []

    def timeout_post(*_args, **_kwargs):
        calls.append(True)
        raise requests.Timeout("read timed out")

    monkeypatch.setattr(policy.requests, "post", timeout_post)

    assert policy._omniroute_call("system", "user") == (None, None)
    assert policy._omniroute_call("system", "user") == (None, None)
    assert len(calls) == 1
    assert "subsequent calls bypass gateway" in capsys.readouterr().out


def test_omniroute_read_timeout_is_retried_once_before_opening_circuit(monkeypatch, capsys):
    _reset(monkeypatch)
    monkeypatch.setenv("OMNIROUTE_BASE_URL", "http://omniroute:20128")
    calls = []

    def timeout_post(*_args, **kwargs):
        calls.append(kwargs["timeout"])
        raise requests.ReadTimeout("upstream response was slow")

    monkeypatch.setattr(policy.requests, "post", timeout_post)

    assert policy._omniroute_call("system", "user") == (None, None)
    assert policy._OMNIROUTE_CIRCUIT_OPEN is False
    assert policy._omniroute_call("system", "user") == (None, None)
    assert policy._OMNIROUTE_CIRCUIT_OPEN is True
    assert policy._omniroute_call("system", "user") == (None, None)
    assert calls == [12.0, 12.0]
    output = capsys.readouterr().out
    assert "read_timeout_streak=1/2" in output
    assert "subsequent calls bypass gateway" in output


def test_omniroute_success_resets_read_timeout_streak(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("OMNIROUTE_BASE_URL", "http://omniroute:20128")
    policy._OMNIROUTE_READ_TIMEOUT_STREAK = 1

    class Response:
        status_code = 200
        headers = {"X-OmniRoute-Decision": "strategy=auto; provider=mistral"}
        text = ""

        @staticmethod
        def json():
            return {"model": "codestral-2508", "choices": [{"message": {"content": '{"ok": true}'}}]}

    observed = {}
    def success_post(*_args, **kwargs):
        observed["timeout"] = kwargs["timeout"]
        return Response()

    monkeypatch.setattr(policy.requests, "post", success_post)

    assert policy._omniroute_call("system", "user") == ('{"ok": true}', "Mistral:codestral-2508")
    assert policy._OMNIROUTE_READ_TIMEOUT_STREAK == 0
    assert observed["timeout"] == 12.0


def test_omniroute_is_inert_when_not_configured(monkeypatch):
    _reset(monkeypatch)
    from src.production_router_policy import _omniroute_call

    assert _omniroute_call("system", "user") == (None, None)



def test_omniroute_primary_requests_json_object_mode(monkeypatch):
    _reset(monkeypatch)
    import src.production_router_policy as production_router_policy

    monkeypatch.setenv("OMNIROUTE_BASE_URL", "http://127.0.0.1:20128")
    calls = {}

    class Response:
        status_code = 200
        text = '{"ok": true}'
        headers = {"X-OmniRoute-Decision": "test-provider"}

        def json(self):
            return {
                "model": "auto/best-free",
                "choices": [{"message": {"content": '{"summary":"ok"}'}}],
            }

    def post(url, **kwargs):
        calls["url"] = url
        calls.update(kwargs)
        return Response()

    monkeypatch.setattr(production_router_policy.requests, "post", post)
    result, provider = production_router_policy._omniroute_call(
        "Return a JSON object only.",
        "Summarize this test input.",
    )

    assert result == '{"summary":"ok"}'
    assert provider == "OmniRoute:auto/best-free"
    assert calls["url"] == "http://127.0.0.1:20128/v1/chat/completions"
    assert calls["json"]["response_format"] == {"type": "json_object"}



def test_openrouter_shared_upstream_429_quarantines_only_the_model_namespace(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("RADAR_MAX_LLM_ATTEMPTS", "4")
    apply()
    monkeypatch.setattr(policy, "_openrouter_free_request_allowed", lambda _deployment_id: True)
    calls = []

    class FakeRouter:
        def completion(self, *, model, **_kwargs):
            calls.append(model)
            if model == "radar-production-1":
                raise RuntimeError("HTTP 429 upstream_provider_shared_pool")
            return type(
                "Response",
                (),
                {"choices": [type("Choice", (), {"message": type("Message", (), {"content": '{"title":"ok"}'})()})()]},
            )()

    deployments = [
        {"model_name": "radar-production-1", "model_info": {"id": "openrouter:google/gemma-4-31b-it:free"}},
        {"model_name": "radar-production-2", "model_info": {"id": "openrouter:google/gemma-4-26b-a4b-it:free"}},
        {"model_name": "radar-production-3", "model_info": {"id": "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free"}},
    ]
    monkeypatch.setattr(router, "_get_litellm_router", lambda: FakeRouter())
    monkeypatch.setattr(router, "_litellm_model_list", lambda: deployments)

    result, provider = router._call_litellm("system", "user")

    assert result == '{"title":"ok"}'
    assert provider == "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free"
    assert calls == ["radar-production-1", "radar-production-3"]
    assert "google" in policy._OPENROUTER_DISABLED_NAMESPACES
    assert len(policy._OPENROUTER_DISABLED_NAMESPACES) == 1
    assert "openrouter" not in router._DISABLED_FAMILIES
    assert router._MODEL_DISABLED_REASON["openrouter:google/gemma-4-31b-it:free"] == "rate_limit"


def test_cloudflare_daily_neuron_quota_is_account_scoped(monkeypatch):
    _reset(monkeypatch)
    assert router._provider_quota_is_family_scoped(
        "cloudflare-ai", "quota", "Cloudflare Workers AI HTTP 429 free Neurons daily quota exceeded"
    )
    assert router._failure_class(
        "Cloudflare Workers AI HTTP 403 permission denied"
    ) == "auth"



def test_nara_daily_free_quota_is_persisted_to_provider_utc_reset(monkeypatch, capfd):
    _reset(monkeypatch)
    monkeypatch.setenv("NARAROUTER_API_KEY", "test-nara")
    monkeypatch.setenv("NARAROUTER_FREE_TIER_CONFIRMED", "1")
    monkeypatch.setenv("RADAR_MAX_LLM_ATTEMPTS", "2")
    apply()

    class FakeRouter:
        def completion(self, **_kwargs):
            raise RuntimeError(
                "NaraRouter auto/bynara: HTTP 429 daily token quota exhausted; tokens per day exceeded"
            )

    deployments = [
        {
            "model_name": "radar-production-1",
            "model_info": {"id": "nararouter:auto/bynara"},
        }
    ]
    monkeypatch.setattr(router, "_get_litellm_router", lambda: FakeRouter())
    monkeypatch.setattr(router, "_litellm_model_list", lambda: deployments)

    result, provider = router._call_litellm("system", "user")

    assert result is None
    assert provider is None
    assert "nararouter" in router._DISABLED_FAMILIES
    output = capfd.readouterr().out
    assert "[Quota Cooldown] scope=provider target=nararouter" in output
    assert "window=daily" in output


def test_kira_trial_quota_disables_provider_for_one_time_trial_window(monkeypatch, capfd):
    _reset(monkeypatch)
    monkeypatch.setenv("KIRAAI_API_KEY", "test-kira")
    monkeypatch.setenv("KIRAAI_FREE_TRIAL_CONFIRMED", "1")
    monkeypatch.setenv("RADAR_MAX_LLM_ATTEMPTS", "2")
    apply()
    calls = []

    class FakeRouter:
        def completion(self, *, model, **_kwargs):
            calls.append(model)
            raise RuntimeError(
                "KiraAI kira-mini-1.0: HTTP 429 free trial quota exhausted"
            )

    deployments = [
        {"model_name": "radar-production-1", "model_info": {"id": "kiraai:kira-mini-1.0"}},
        {"model_name": "radar-production-2", "model_info": {"id": "kiraai:kira-mini-1.1"}},
        {"model_name": "radar-production-3", "model_info": {"id": "groq:openai/gpt-oss-20b"}},
    ]
    monkeypatch.setattr(router, "_get_litellm_router", lambda: FakeRouter())
    monkeypatch.setattr(router, "_litellm_model_list", lambda: deployments)

    result, provider = router._call_litellm("system", "user")

    assert result is None
    assert provider is None
    assert calls == ["radar-production-1"]
    assert "kiraai" in router._DISABLED_FAMILIES
    output = capfd.readouterr().out
    assert "[Quota Cooldown] scope=provider target=kiraai" in output
    assert "window=trial" in output
    assert "delay_seconds=31536000.0" in output


def test_kira_trial_quota_is_provider_scoped_but_wallet_billing_is_still_billing():
    trial_message = "KiraAI kira-mini-1.0 HTTP 429 free trial quota exhausted"
    assert router._failure_class(trial_message) == "quota"
    assert policy._is_provider_quota(trial_message)
    assert router._provider_quota_is_family_scoped("kiraai", "quota", trial_message)

    wallet_message = "KiraAI HTTP 402 insufficient VND wallet balance"
    assert router._failure_class(wallet_message) == "billing"
    assert router._provider_quota_is_family_scoped("kiraai", "billing", wallet_message)
