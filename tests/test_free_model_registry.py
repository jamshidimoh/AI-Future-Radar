from pathlib import Path

import src.free_model_registry as registry
import src.llm_router_light as router

ROOT = Path(__file__).resolve().parents[1]


def _reset(monkeypatch):
    router._DISABLED.clear()
    router._DISABLED_FAMILIES.clear()
    router._MODEL_DISABLED_UNTIL.clear()
    router._CHAIN_CACHE = None
    router._LITELLM_ROUTER = None
    router._LITELLM_ROUTER_KEY = None
    router._PRODUCTION_POLICY_APPLIED = True
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter")
    monkeypatch.delenv("KIRAAI_API_KEY", raising=False)
    monkeypatch.delenv("KIRAAI_FREE_TRIAL_CONFIRMED", raising=False)
    monkeypatch.delenv("NARAROUTER_API_KEY", raising=False)
    monkeypatch.delenv("NARAROUTER_FREE_TIER_CONFIRMED", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini")
    monkeypatch.setenv("RADAR_ENABLE_GEMINI_FALLBACK", "1")
    monkeypatch.delenv("RADAR_ENABLE_HF_FALLBACK", raising=False)
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)


def test_provider_families_are_interleaved_for_resilient_runtime_order():
    entries = [
        {"family": "groq", "id": "g1", "quality_score": 100},
        {"family": "groq", "id": "g2", "quality_score": 90},
        {"family": "openrouter", "id": "o1", "quality_score": 99},
        {"family": "openrouter", "id": "o2", "quality_score": 89},
        {"family": "kiraai", "id": "k1", "quality_score": 98},
    ]
    ordered = registry._interleave_provider_families(entries)
    assert [row["id"] for row in ordered] == ["g1", "o1", "k1", "g2", "o2"]


def test_runtime_chain_does_not_exhaust_groq_before_openrouter(monkeypatch):
    _reset(monkeypatch)
    names = [name for name, _ in registry.build_production_chain(router)]
    groq_positions = [i for i, name in enumerate(names) if name.startswith("Groq:")]
    openrouter_positions = [i for i, name in enumerate(names) if name.startswith("OpenRouter:")]
    assert groq_positions and openrouter_positions
    assert min(openrouter_positions) < max(groq_positions)
    assert "OpenRouter:openrouter/free" not in names


def test_kiraai_free_trial_is_opt_in_and_only_kira_prefixed_model_is_admitted(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("KIRAAI_API_KEY", "test-kira")
    names = [name for name, _ in registry.build_production_chain(router)]
    assert not any(name.startswith("KiraAI:") for name in names)

    monkeypatch.setenv("KIRAAI_FREE_TRIAL_CONFIRMED", "1")
    names = [name for name, _ in registry.build_production_chain(router)]
    assert "KiraAI:kira-mini-1.0" in names
    assert not any(name.startswith("KiraAI:") and not name.startswith("KiraAI:kira-") for name in names)
    assert "KiraAI:minimax-m3-free" not in names
    assert "KiraAI:kira-auto" not in names


def test_kira_registry_only_contains_kira_owned_free_trial_model(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("KIRAAI_API_KEY", "test-kira")
    monkeypatch.setenv("KIRAAI_FREE_TRIAL_CONFIRMED", "1")
    rows = {row["id"]: row for row in registry.canonical_entries() if row["family"] == "kiraai"}
    assert set(rows) == {"kira-mini-1.0"}
    assert rows["kira-mini-1.0"]["free"] is True


def test_retired_nemotron_nano_and_qwen38_are_not_trusted(monkeypatch):
    _reset(monkeypatch)
    rows = registry.canonical_entries()
    ids = {row["id"] for row in rows}
    assert "qwen/qwen3.8-27b" not in ids
    assert "nvidia/nemotron-3-nano-30b-a3b:free" not in ids
    assert "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free" in ids


def test_nemotron_ultra_uses_prompt_json_not_response_format(monkeypatch):
    _reset(monkeypatch)
    seen = {}

    class Response:
        status_code = 200
        text = ""
        def json(self):
            return {"choices": [{"message": {"content": '{"ok":true}'}}]}
        def raise_for_status(self):
            return None

    def post(_url, **kwargs):
        seen.update(kwargs.get("json", {}))
        return Response()

    monkeypatch.setattr(router.requests, "post", post)
    result = router._openrouter("system", "user", "nvidia/nemotron-3-ultra-550b-a55b:free")
    assert result == '{"ok":true}'
    assert "response_format" not in seen


def test_kiraai_adapter_is_openai_compatible(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("KIRAAI_API_KEY", "test-kira")
    monkeypatch.setenv("KIRAAI_FREE_TRIAL_CONFIRMED", "1")
    seen = {}

    class Response:
        status_code = 200
        text = ""
        def json(self):
            return {"choices": [{"message": {"content": '{"ok":true}'}}]}
        def raise_for_status(self):
            return None

    def post(url, **kwargs):
        seen["url"] = url
        seen["json"] = kwargs["json"]
        return Response()

    monkeypatch.setattr(registry.requests, "post", post)
    fn = dict(registry.build_production_chain(router))["KiraAI:kira-mini-1.0"]
    assert fn("system", "user") == '{"ok":true}'
    assert seen["url"] == "https://kiraai.vn/api/v1/chat/completions"
    assert seen["json"]["model"] == "kira-mini-1.0"
    assert seen["json"]["max_tokens"] == 700


def test_quota_is_model_scoped_and_openrouter_daily_limit_is_family_scoped(monkeypatch):
    _reset(monkeypatch)

    def groq_quota(*_args, **_kwargs):
        raise router.QuotaExceeded("Groq openai/gpt-oss-120b: HTTP 429")
    def groq_ok(*_args, **_kwargs):
        return '{"ok":true}'

    result, provider = router.call_llm_with_fallback("s", "u", providers=[
        ("Groq:openai/gpt-oss-120b", groq_quota),
        ("Groq:qwen/qwen3.6-27b", groq_ok),
    ])
    assert result == '{"ok":true}'
    assert provider == "Groq:qwen/qwen3.6-27b"
    assert "groq" not in router._DISABLED_FAMILIES

    _reset(monkeypatch)
    def or_daily(*_args, **_kwargs):
        raise router.QuotaExceeded("OpenRouter model: HTTP 429 free tier requests/day exceeded")
    def or_sibling(*_args, **_kwargs):
        return '{"ok":true}'

    result, provider = router.call_llm_with_fallback("s", "u", providers=[
        ("OpenRouter:a:free", or_daily),
        ("OpenRouter:b:free", or_sibling),
        ("Groq:qwen/qwen3.6-27b", groq_ok),
    ])
    assert result == '{"ok":true}'
    assert provider == "Groq:qwen/qwen3.6-27b"
    assert "openrouter" in router._DISABLED_FAMILIES


def test_removed_gemini_provider_cannot_be_reenabled_by_legacy_env(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini")
    monkeypatch.setenv("RADAR_ENABLE_GEMINI_FALLBACK", "1")
    names = [name for name, _ in registry.build_production_chain(router)]
    assert "Gemini" not in names
    assert not any(name.casefold().startswith(("ollama", "localollama")) for name in names)
    assert "HuggingFace" not in names



def test_discovered_media_models_are_not_promoted_to_production_json_chain(monkeypatch):
    _reset(monkeypatch)
    names = [name for name, _ in registry.build_production_chain(router)]
    assert not any("lyria" in name.casefold() for name in names)


def test_cloudflare_workers_ai_requires_token_and_account_id(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-cloudflare-token")
    assert not any(row["family"] == "cloudflare-ai" for row in registry.canonical_entries())

    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "test-account")
    rows = [row for row in registry.canonical_entries() if row["family"] == "cloudflare-ai"]
    assert {row["id"] for row in rows} == {
        "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
        "@cf/meta/llama-3.1-8b-instruct-fast",
    }
    names = [name for name, _ in registry.build_production_chain(router)]
    assert "Cloudflare-AI:@cf/meta/llama-3.3-70b-instruct-fp8-fast" in names
    assert "Cloudflare-AI:@cf/meta/llama-3.1-8b-instruct-fast" in names


def test_cloudflare_litellm_deployments_use_account_scoped_openai_endpoint(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-cloudflare-token")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "account-123")
    rows = registry.build_litellm_model_list()
    deployment = next(
        row for row in rows
        if row["model_info"]["id"] == "cloudflare-ai:@cf/meta/llama-3.3-70b-instruct-fp8-fast"
    )
    params = deployment["litellm_params"]
    assert params["model"] == "openai/@cf/meta/llama-3.3-70b-instruct-fp8-fast"
    assert params["api_key"] == "test-cloudflare-token"
    assert params["api_base"] == (
        "https://api.cloudflare.com/client/v4/accounts/account-123/ai/v1"
    )


def test_cloudflare_direct_adapter_sends_json_mode_and_extracts_content(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-cloudflare-token")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "account-123")
    seen = {}

    class Response:
        status_code = 200
        text = ""

        @staticmethod
        def json():
            return {"choices": [{"message": {"content": '{"ok":true}'}}]}

        @staticmethod
        def raise_for_status():
            return None

    def post(url, **kwargs):
        seen["url"] = url
        seen["headers"] = kwargs["headers"]
        seen["json"] = kwargs["json"]
        return Response()

    monkeypatch.setattr(router.requests, "post", post)
    result = router._cloudflare_ai(
        "system", "user", "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
    )
    assert result == '{"ok":true}'
    assert seen["url"] == (
        "https://api.cloudflare.com/client/v4/accounts/account-123/ai/v1/chat/completions"
    )
    assert seen["headers"]["Authorization"] == "Bearer test-cloudflare-token"
    assert seen["json"]["response_format"] == {"type": "json_object"}



def test_kira_partner_model_is_rejected_even_when_free_trial_is_confirmed(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("KIRAAI_API_KEY", "test-kira")
    monkeypatch.setenv("KIRAAI_FREE_TRIAL_CONFIRMED", "1")
    try:
        registry._kiraai_call(router, "system", "user", "minimax-m3-free")
    except router.QuotaExceeded as exc:
        assert "Kira-prefixed" in str(exc)
    else:
        raise AssertionError("A wallet-billed partner model must never enter the free trial route")


def test_dynamic_discovery_cannot_reintroduce_paid_kira_or_nara_routes(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("KIRAAI_API_KEY", "test-kira")
    monkeypatch.setenv("KIRAAI_FREE_TRIAL_CONFIRMED", "1")
    monkeypatch.setenv("NARAROUTER_API_KEY", "test-nara")
    monkeypatch.setenv("NARAROUTER_FREE_TIER_CONFIRMED", "1")
    monkeypatch.setattr(
        registry,
        "discovered_candidates",
        lambda: [
            {
                "id": "minimax-m3-free",
                "family": "kiraai",
                "free": True,
                "chat_capable": True,
                "json_capable": True,
                "quality_score": 99,
            },
            {
                "id": "qwen3.8-max-free",
                "family": "kiraai",
                "free": True,
                "chat_capable": True,
                "json_capable": True,
                "quality_score": 99,
            },
            {
                "id": "gpt-6.1-sol",
                "family": "nararouter",
                "free": True,
                "chat_capable": True,
                "json_capable": True,
                "quality_score": 99,
            },
        ],
    )

    entries = registry.canonical_entries()
    assert not any(row["family"] == "nararouter" for row in entries)
    assert not any(
        row["family"] == "kiraai" and row["id"] != "kira-mini-1.0"
        for row in entries
    )


def test_manual_kira_litellm_deployment_cannot_bypass_free_trial_model_gate(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("KIRAAI_API_KEY", "test-kira")
    calls = []

    class FakeRouter:
        def completion(self, **kwargs):
            calls.append(kwargs)
            return None

    deployment = {
        "model_name": "radar-production-manual",
        "model_info": {"id": "kiraai:minimax-m3-free", "response_format": True},
    }
    try:
        router._call_direct_deployment(
            FakeRouter(), deployment, "system", "user", max_tokens=128, timeout=1
        )
    except router.QuotaExceeded as exc:
        assert "free-plan confirmation or credential" in str(exc)
    else:
        raise AssertionError("A hand-built LiteLLM deployment must not bypass the Kira free gate")
    assert calls == []


def test_confirmed_kira_trial_still_rejects_partner_model_on_direct_path(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("KIRAAI_API_KEY", "test-kira")
    monkeypatch.setenv("KIRAAI_FREE_TRIAL_CONFIRMED", "1")
    calls = []

    class FakeRouter:
        def completion(self, **kwargs):
            calls.append(kwargs)
            return None

    deployment = {
        "model_name": "radar-production-manual",
        "model_info": {"id": "kiraai:qwen3.8-max-free", "response_format": True},
    }
    try:
        router._call_direct_deployment(
            FakeRouter(), deployment, "system", "user", max_tokens=128, timeout=1
        )
    except router.QuotaExceeded as exc:
        assert "only Kira-owned kira- models" in str(exc)
    else:
        raise AssertionError("A Kira trial must not route a partner model")
    assert calls == []
