from __future__ import annotations

import yaml

import src.free_model_registry as registry
import src.llm_router_light as router
import src.production_router_policy as policy


def _reset(monkeypatch):
    router._DISABLED.clear()
    router._DISABLED_FAMILIES.clear()
    router._MODEL_DISABLED_UNTIL.clear()
    router._MODEL_DISABLED_REASON.clear()
    router._CHAIN_CACHE = None
    router._LITELLM_ROUTER = None
    router._LITELLM_ROUTER_KEY = None
    router._PRODUCTION_POLICY_APPLIED = False
    router._PRODUCTION_CIRCUIT_BREAKER_INSTALLED = False
    router._PRODUCTION_CIRCUIT_OPEN = False
    policy._LAST_HEALTHY_DEPLOYMENT = None
    policy._OMNIROUTE_CIRCUIT_OPEN = False
    policy._OMNIROUTE_READ_TIMEOUT_STREAK = 0
    policy._OMNIROUTE_CIRCUIT_RETRY_AT = 0.0
    policy._OMNIROUTE_CIRCUIT_FAILURES = 0
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter")
    monkeypatch.delenv("GITHUB_MODELS_TOKEN", raising=False)
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    monkeypatch.delenv("CEREBRAS_FREE_TIER_CONFIRMED", raising=False)
    monkeypatch.delenv("KIRAAI_API_KEY", raising=False)
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("OMNIROUTE_BASE_URL", raising=False)
    monkeypatch.delenv("RADAR_ENABLE_OPENROUTER_FREE_ROUTER", raising=False)
    monkeypatch.delenv("RADAR_ENABLE_HF_FALLBACK", raising=False)


def test_registry_zero_paid_model_invariant(monkeypatch):
    _reset(monkeypatch)
    data = yaml.safe_load(registry.REGISTRY_PATH.read_text(encoding="utf-8"))
    reg = data["registry"]
    assert reg["require_free"] is True
    for prov in reg["providers"]:
        family = prov["family"]
        for model in prov.get("models") or []:
            if model.get("enabled", True) is False:
                continue
            assert model.get("free") is True or model.get("id") in {
                "dots-3-note-preview",
                "liquid/lfm-2.5-2.6b:free",
            }
            if family == "openrouter":
                assert model["id"].endswith(":free"), f"Non-free OpenRouter ID: {model['id']}"

    assert registry.is_explicitly_free_openrouter_model("z-ai/glm-5.3:free") is True
    assert registry.is_explicitly_free_openrouter_model("openai/gpt-4o") is False
    assert registry._blocked_model_id("openrouter", "openai/gpt-4o") is True
    assert registry._blocked_model_id("openrouter", "openrouter/free") is True
    assert registry._blocked_model_id("openrouter", "z-ai/glm-5.3:free") is False


def test_upgraded_openrouter_models_outrank_tiny_models(monkeypatch):
    _reset(monkeypatch)
    rows = [r for r in registry.canonical_entries() if r["family"] == "openrouter"]
    by_id = {r["id"]: r for r in rows}

    for promoted in (
        "z-ai/glm-5.3:free",
        "nvidia/nemotron-3.5-super-vl:free",
        "prime-intellect/intellect-4:free",
        "qwen/qwen3.8-27b:free",
        "nvidia/nemotron-3.5-lightning:free",
    ):
        assert promoted in by_id, f"Missing promoted model: {promoted}"
        assert by_id[promoted]["quality_score"] > by_id["liquid/lfm-3-1.7b:free"]["quality_score"]

    groq_ids = {r["id"] for r in registry.canonical_entries() if r["family"] == "groq"}
    assert "qwen/qwen3.8-27b" not in groq_ids


def test_rank_deployments_demotes_invalid_and_applies_sticky():
    deployments = [
        {"model_name": "m1", "model_info": {"id": "groq:model-a"}},
        {"model_name": "m2", "model_info": {"id": "openrouter:model-b:free"}},
        {"model_name": "m3", "model_info": {"id": "openrouter:model-c:free"}},
    ]
    health = {
        "models": {
            "groq:model-a": {"last_error": "invalid_response"},
        }
    }
    ordered = policy.rank_deployments_for_runtime(
        deployments,
        health=health,
        sticky_id="openrouter:model-c:free",
    )
    assert [d["model_info"]["id"] for d in ordered] == [
        "openrouter:model-c:free",
        "openrouter:model-b:free",
        "groq:model-a",
    ]

    # Never stick to a model penalized with invalid_response.
    ordered_bad_sticky = policy.rank_deployments_for_runtime(
        deployments,
        health=health,
        sticky_id="groq:model-a",
    )
    assert [d["model_info"]["id"] for d in ordered_bad_sticky] == [
        "openrouter:model-b:free",
        "openrouter:model-c:free",
        "groq:model-a",
    ]


def test_sticky_healthy_model_fast_path_reuses_and_clears_on_failure(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("RADAR_MAX_LLM_ATTEMPTS", "4")
    policy.apply()
    calls = []
    fail_b = False

    class FakeRouter:
        def completion(self, *, model, **_kwargs):
            calls.append(model)
            if model == "radar-production-1":
                raise RuntimeError("HTTP 503 temporary")
            if model == "radar-production-2" and fail_b:
                raise RuntimeError("HTTP 503 temporary")
            return type(
                "Response",
                (),
                {
                    "model": model,
                    "choices": [
                        type(
                            "Choice",
                            (),
                            {"message": type("Message", (), {"content": '{"ok":true}'})()},
                        )()
                    ],
                },
            )()

    deployments = [
        {"model_name": "radar-production-1", "model_info": {"id": "groq:model-a"}},
        {"model_name": "radar-production-2", "model_info": {"id": "groq:model-b"}},
        {"model_name": "radar-production-3", "model_info": {"id": "groq:model-c"}},
    ]
    monkeypatch.setattr(router, "_get_litellm_router", lambda: FakeRouter())
    monkeypatch.setattr(router, "_litellm_model_list", lambda: deployments)
    monkeypatch.setattr(policy, "_load_health", lambda: {"models": {}, "providers": {}})

    res1, prov1 = router._call_litellm("s", "u")
    assert res1 == '{"ok":true}'
    assert prov1 == "groq:model-b"
    assert policy._LAST_HEALTHY_DEPLOYMENT == "groq:model-b"

    calls.clear()
    res2, prov2 = router._call_litellm("s", "u")
    assert res2 == '{"ok":true}'
    assert prov2 == "groq:model-b"
    assert calls == ["radar-production-2"]

    fail_b = True
    calls.clear()
    res3, prov3 = router._call_litellm("s", "u")
    assert res3 == '{"ok":true}'
    assert prov3 == "groq:model-c"
    assert policy._LAST_HEALTHY_DEPLOYMENT == "groq:model-c"
    assert calls[0] == "radar-production-2"


def test_cerebras_is_completely_removed_and_not_configured(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("CEREBRAS_API_KEY", "test-cerebras")
    monkeypatch.setenv("CEREBRAS_FREE_TIER_CONFIRMED", "1")
    data = yaml.safe_load(registry.REGISTRY_PATH.read_text(encoding="utf-8"))
    families = {p.get("family") for p in data["registry"]["providers"]}
    assert "cerebras" not in families
    assert "cerebras" not in registry._PROVIDER_ORDER
    assert not hasattr(router, "_cerebras")
    assert not any(r["family"] == "cerebras" for r in registry.canonical_entries())
    assert router._provider_credential_available("Cerebras:qwen-3.8-27b") is False


def test_github_models_is_opt_in_no_card_provider(monkeypatch):
    _reset(monkeypatch)
    assert not any(r["family"] == "github-models" for r in registry.canonical_entries())
    assert router._provider_credential_available("GitHub-Models:openai/gpt-4o-mini") is False

    monkeypatch.setenv("GITHUB_MODELS_TOKEN", "ghp_test_token")
    rows = [r for r in registry.canonical_entries() if r["family"] == "github-models"]
    assert {r["id"] for r in rows} == {
        "openai/gpt-4o",
        "meta/Meta-Llama-3.1-70B-Instruct",
        "openai/gpt-4o-mini",
    }
    assert router._provider_credential_available("GitHub-Models:openai/gpt-4o-mini") is True

    litellm_rows = registry.build_litellm_model_list()
    dep = next(r for r in litellm_rows if r["model_info"]["provider_family"] == "github-models")
    assert dep["litellm_params"]["api_base"] == "https://models.github.ai/inference"
    assert dep["litellm_params"]["model"].startswith("openai/")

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
        seen["json"] = kwargs["json"]
        return Response()

    monkeypatch.setattr(router.requests, "post", post)
    assert router._github_models("sys", "usr", "openai/gpt-4o-mini") == '{"ok":true}'
    assert seen["url"] == "https://models.github.ai/inference/chat/completions"
    assert seen["json"]["response_format"] == {"type": "json_object"}


def test_cloudflare_nocard_models_present_and_prioritized(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-cf-token")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "test-cf-account")
    rows = [r for r in registry.canonical_entries() if r["family"] == "cloudflare-ai"]
    ids = [r["id"] for r in rows]
    assert ids[0] == "@cf/meta/llama-4-scout-17b-16e-instruct"
    assert "@cf/mistralai/mistral-small-3.1-24b-instruct" in ids
    assert "@cf/qwen/qwq-32b" in ids
    assert "@cf/meta/llama-3.3-70b-instruct-fp8-fast" in ids
    assert "@cf/meta/llama-3.1-8b-instruct-fast" in ids
