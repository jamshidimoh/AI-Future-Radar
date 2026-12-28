from __future__ import annotations

import yaml

import src.free_model_registry as registry
import src.production_router_policy as policy


def test_rank_deployments_demotes_both_invalid_response_and_model_errors():
    deployments = [
        {"model_name": "m1", "model_info": {"id": "openrouter:nemotron-ultra:free"}},
        {"model_name": "m2", "model_info": {"id": "openrouter:flint:free"}},
        {"model_name": "m3", "model_info": {"id": "openrouter:glm-5.3:free"}},
        {"model_name": "m4", "model_info": {"id": "openrouter:gemma-4-31b-it:free"}},
    ]
    health = {
        "models": {
            "openrouter:nemotron-ultra:free": {"last_error": "model"},
            "openrouter:flint:free": {"last_error": "invalid_response"},
        }
    }
    ordered = policy.rank_deployments_for_runtime(
        deployments,
        health=health,
        sticky_id="openrouter:nemotron-ultra:free",
    )
    assert [d["model_info"]["id"] for d in ordered] == [
        "openrouter:glm-5.3:free",
        "openrouter:gemma-4-31b-it:free",
        "openrouter:nemotron-ultra:free",
        "openrouter:flint:free",
    ]


def test_reliable_openrouter_models_outrank_quarantined_invalid_response_models(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("GITHUB_MODELS_TOKEN", raising=False)
    monkeypatch.delenv("KIRAAI_API_KEY", raising=False)

    rows = {r["id"]: r for r in registry.canonical_entries() if r["family"] == "openrouter"}
    reliable = [
        "z-ai/glm-5.3:free",
        "openai/gpt-oss-120b:free",
        "google/gemma-4-31b-it:free",
        "qwen/qwen3-next-80b-a3b-instruct:free",
    ]
    quarantined = [
        "nvidia/nemotron-3.5-super-vl:free",
        "prime-intellect/intellect-4:free",
        "nvidia/nemotron-3.5-lightning:free",
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
        "recursive/flint-v1.1:free",
        "~recursive/flint-latest:free",
        "liquid/lfm-3-1.7b:free",
    ]
    min_reliable = min(rows[mid]["quality_score"] for mid in reliable)
    for bad in quarantined:
        assert rows[bad]["quality_score"] < min_reliable, f"{bad} should be below reliable models"
        assert rows[bad]["response_format"] is False, f"{bad} should disable strict response_format"


def test_zero_payment_no_card_invariants_preserved():
    data = yaml.safe_load(registry.REGISTRY_PATH.read_text(encoding="utf-8"))
    reg = data["registry"]
    assert reg["require_free"] is True
    families = {p["family"] for p in reg["providers"]}
    assert "cerebras" not in families
    for prov in reg["providers"]:
        if prov["family"] == "openrouter":
            for model in prov["models"]:
                assert model["id"].endswith(":free")
