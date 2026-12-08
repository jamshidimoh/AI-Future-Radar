import json
from pathlib import Path

import scripts.update_llm_health_state as persistence
from src.free_model_service import FreeModelIntelligence

ROOT = Path(__file__).resolve().parents[1]


def _entry(model_id, family="openrouter", quality=90):
    return {
        "id": model_id,
        "deployment_id": f"{family}:{model_id}",
        "family": family,
        "free": True,
        "chat_capable": True,
        "json_capable": True,
        "quality_score": quality,
        "priority": 1,
    }


def test_model_failure_survives_new_intelligence_instance(tmp_path):
    state = tmp_path / "llm_health.json"
    first = FreeModelIntelligence(state, persist=True)
    first.mark_failure("openrouter:model-a", "HTTP 429", 3600)

    second = FreeModelIntelligence(state, persist=True)
    ranked = second.rank([_entry("model-a"), _entry("model-b", quality=80)])
    assert [row["id"] for row in ranked] == ["model-b"]


def test_provider_quota_skips_sibling_models_after_new_run(tmp_path):
    state = tmp_path / "llm_health.json"
    first = FreeModelIntelligence(state, persist=True)
    first.mark_failure("openrouter:model-a", "HTTP 402 account_limit", 3600, provider_family="openrouter", provider_scope=True)

    second = FreeModelIntelligence(state, persist=True)
    ranked = second.rank([_entry("model-a"), _entry("model-b", quality=80), _entry("other", family="groq", quality=70)])
    assert [row["id"] for row in ranked] == ["other"]


def test_log_persistence_distinguishes_plain_429_from_account_quota(tmp_path, monkeypatch):
    state = tmp_path / "llm_health.json"
    log = tmp_path / "run.log"
    log.write_text(
        "[LiteLLM Router] failed=openrouter:model-a type=QuotaExceeded: HTTP 429 rate limit\n"
        "[LiteLLM Router] failed=openrouter:model-b type=QuotaExceeded: HTTP 402 account_limit\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(persistence, "STATE_PATH", state)
    monkeypatch.setattr(persistence.sys, "argv", ["update_llm_health_state.py", str(log)])
    assert persistence.main() == 0
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert "openrouter:model-a" in payload["models"]
    assert "openrouter:model-b" in payload["models"]
    assert "openrouter" in payload["providers"]


def test_quota_window_persistence_preserves_exact_daily_provider_and_model_resets(tmp_path, monkeypatch):
    state = tmp_path / "llm_health.json"
    log = tmp_path / "run.log"
    log.write_text(
        "[Light Router] success=OpenRouter:model-a:free model=openrouter/model-a:free\n"
        "[Quota Cooldown] scope=provider target=openrouter disabled_until=4102444800.000 "
        "delay_seconds=86400.0 window=daily reason=quota\n"
        "[Light Router] success=Groq:openai/gpt-oss-120b model=groq/openai/gpt-oss-120b\n"
        "[Quota Cooldown] scope=model target=groq:openai/gpt-oss-120b "
        "disabled_until=4102444800.000 delay_seconds=86400.0 window=daily reason=quota\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(persistence, "STATE_PATH", state)
    monkeypatch.setattr(persistence.sys, "argv", ["update_llm_health_state.py", str(log)])

    assert persistence.main() == 0
    payload = json.loads(state.read_text(encoding="utf-8"))

    assert payload["providers"]["openrouter"]["disabled_until"] == 4102444800.0
    assert payload["providers"]["openrouter"]["last_error"] == "quota"
    assert payload["models"]["groq:openai/gpt-oss-120b"]["disabled_until"] == 4102444800.0
    assert payload["models"]["groq:openai/gpt-oss-120b"]["last_error"] == "quota"


def test_minute_window_cooldown_is_released_as_rate_limit(tmp_path, monkeypatch):
    state = tmp_path / "llm_health.json"
    log = tmp_path / "run.log"
    log.write_text(
        "[Production Circuit] failed=openrouter:model-a:free reason=rate_limit scope=provider: HTTP 429 free-models-per-minute\n"
        "[Quota Cooldown] scope=provider target=openrouter disabled_until=4102444860.000 "
        "delay_seconds=60.0 window=minute reason=quota\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(persistence, "STATE_PATH", state)
    monkeypatch.setattr(persistence.sys, "argv", ["update_llm_health_state.py", str(log)])

    assert persistence.main() == 0
    payload = json.loads(state.read_text(encoding="utf-8"))

    assert payload["providers"]["openrouter"]["disabled_until"] == 4102444860.0
    assert payload["providers"]["openrouter"]["last_error"] == "rate_limit"


def test_quota_cooldown_event_order_survives_or_clears_on_later_success():
    initial = {
        "models": {},
        "providers": {"openrouter": {"disabled_until": 4102444800, "last_error": "quota"}},
    }
    daily_cooldown = (
        "[Quota Cooldown] scope=provider target=openrouter disabled_until=4102444800.000 "
        "delay_seconds=86400.0 window=daily reason=quota"
    )
    success = "[Light Router] success=OpenRouter:model-a:free model=openrouter/model-a:free"

    after_success_then_quota = persistence.clear_successful_health_records(
        initial, [success, daily_cooldown]
    )
    assert "openrouter" in after_success_then_quota["providers"]

    after_quota_then_success = persistence.clear_successful_health_records(
        initial, [daily_cooldown, success]
    )
    assert "openrouter" not in after_quota_then_success["providers"]


def test_provider_warning_failure_is_persisted(tmp_path, monkeypatch):
    state = tmp_path / "llm_health.json"
    log = tmp_path / "run.log"
    log.write_text(
        "2026-09-13 WARNING src.llm_router_light: Provider quota attempt failed "
        "provider=groq model=qwen/qwen3.6-27b exception=QuotaExceeded: Groq qwen/qwen3.6-27b: HTTP 429 rate limit\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(persistence, "STATE_PATH", state)
    monkeypatch.setattr(persistence.sys, "argv", ["update_llm_health_state.py", str(log)])
    assert persistence.main() == 0
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert "groq:qwen/qwen3.6-27b" in payload["models"]
    assert payload["telemetry"]["observed_failures"] == 1


def test_provider_warning_failure_after_success_is_persisted(tmp_path, monkeypatch):
    state = tmp_path / "llm_health.json"
    log = tmp_path / "run.log"
    log.write_text(
        "[Light Router] success=Groq:qwen/qwen3.6-27b\n"
        "2026-09-13 WARNING src.llm_router_light: Provider quota attempt failed "
        "provider=groq model=Groq:qwen/qwen3.6-27b exception=QuotaExceeded: HTTP 429 rate limit\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(persistence, "STATE_PATH", state)
    monkeypatch.setattr(persistence.sys, "argv", ["update_llm_health_state.py", str(log)])
    assert persistence.main() == 0
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert "groq:qwen/qwen3.6-27b" in payload["models"]
    assert payload["telemetry"]["observed_failures"] == 1


def test_success_after_failure_clears_latest_model_state(tmp_path, monkeypatch):
    state = tmp_path / "llm_health.json"
    log = tmp_path / "run.log"
    log.write_text(
        "2026-09-13 WARNING src.llm_router_light: Provider quota attempt failed "
        "provider=groq model=Groq:qwen/qwen3.6-27b exception=QuotaExceeded: HTTP 429 rate limit\n"
        "[Light Router] success=Groq:qwen/qwen3.6-27b\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(persistence, "STATE_PATH", state)
    monkeypatch.setattr(persistence.sys, "argv", ["update_llm_health_state.py", str(log)])
    assert persistence.main() == 0
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert "groq:qwen/qwen3.6-27b" not in payload["models"]
    assert payload["telemetry"]["observed_failures"] == 1


def test_production_circuit_log_is_persisted(tmp_path, monkeypatch):
    state = tmp_path / "llm_health.json"
    log = tmp_path / "run.log"
    log.write_text(
        "[Production Circuit] failed=openrouter:model-a reason=rate_limit scope=model: HTTP 429 upstream_provider_shared_pool\n"
        "[Production Circuit] success=groq:model-b model=groq/model-b attempts=2\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(persistence, "STATE_PATH", state)
    monkeypatch.setattr(persistence.sys, "argv", ["update_llm_health_state.py", str(log)])
    assert persistence.main() == 0
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert "openrouter:model-a" in payload["models"]
    assert "groq:model-b" not in payload["models"]


def test_light_router_log_is_persisted(tmp_path, monkeypatch):
    state = tmp_path / "llm_health.json"
    log = tmp_path / "run.log"
    log.write_text(
        "[Light Router] failed=groq:model-a reason=rate_limit scope=model: HTTP 429 rate limit\n"
        "[Light Router] success=groq:model-b model=groq/model-b attempts=1\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(persistence, "STATE_PATH", state)
    monkeypatch.setattr(persistence.sys, "argv", ["update_llm_health_state.py", str(log)])
    assert persistence.main() == 0
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert "groq:model-a" in payload["models"]
    assert "groq:model-b" not in payload["models"]


def test_success_removes_persisted_model_failure(tmp_path, monkeypatch):
    state = tmp_path / "llm_health.json"
    log = tmp_path / "run.log"
    log.write_text(
        "[LiteLLM Router] failed=groq:model-a type=QuotaExceeded: HTTP 429 rate limit\n"
        "[LiteLLM Router] success=groq:model-a model=model-a\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(persistence, "STATE_PATH", state)
    monkeypatch.setattr(persistence.sys, "argv", ["update_llm_health_state.py", str(log)])
    assert persistence.main() == 0
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert "groq:model-a" not in payload["models"]



def test_legacy_mixed_case_model_state_is_migrated_and_cleared_by_success(tmp_path, monkeypatch):
    state = tmp_path / "llm_health.json"
    state.write_text(json.dumps({
        "models": {
            "Groq:qwen/qwen3.6-27b": {
                "failures": 2,
                "disabled_until": 0,
                "last_error": "rate_limit",
                "last_success": 0,
            }
        },
        "providers": {},
    }), encoding="utf-8")
    log = tmp_path / "run.log"
    log.write_text("[Light Router] success=groq:qwen/qwen3.6-27b model=groq/qwen3.6-27b\n", encoding="utf-8")
    monkeypatch.setattr(persistence, "STATE_PATH", state)
    monkeypatch.setattr(persistence.sys, "argv", ["update_llm_health_state.py", str(log)])
    assert persistence.main() == 0
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert "groq:qwen/qwen3.6-27b" not in payload["models"]



def test_intelligence_blocks_runtime_model_from_legacy_mixed_case_health(tmp_path):
    state = tmp_path / "llm_health.json"
    state.write_text(json.dumps({
        "models": {
            "Groq:openai/gpt-oss-120b": {
                "failures": 1,
                "disabled_until": 4102444800,
                "last_error": "rate_limit",
                "last_success": 0,
            }
        },
        "providers": {},
    }), encoding="utf-8")
    intelligence = FreeModelIntelligence(state, persist=True)
    ranked = intelligence.rank([_entry("openai/gpt-oss-120b", family="groq", quality=90)])
    assert ranked == []



def test_provider_success_after_quota_failure_clears_provider_cooldown(tmp_path, monkeypatch):
    state = tmp_path / "llm_health.json"
    log = tmp_path / "run.log"
    log.write_text(
        "2026-10-15 WARNING src.llm_router_light: Provider quota attempt failed "
        "provider=groq model=openai/gpt-oss-20b exception=QuotaExceeded: HTTP 429 rate limit\n"
        "[Light Router] success=Groq:openai/gpt-oss-20b\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(persistence, "STATE_PATH", state)
    monkeypatch.setattr(persistence.sys, "argv", ["update_llm_health_state.py", str(log)])
    assert persistence.main() == 0
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert "groq:openai/gpt-oss-20b" not in payload["models"]
    assert "groq" not in payload["providers"]


def test_health_snapshot_merge_never_resurrects_cleared_cooldown():
    from scripts.llm_health_state_merge import merge_llm_health_state, snapshot_time

    remote = {
        "updated_at": 100.0,
        "telemetry": {"updated_at": 100.0, "observed_failures": 9},
        "models": {"groq:model-a": {"disabled_until": 9000.0}},
        "providers": {"groq": {"disabled_until": 9000.0}},
    }
    local = {
        "updated_at": 200.0,
        "telemetry": {"updated_at": 200.0, "observed_failures": 1},
        "models": {},
        "providers": {},
    }
    merged = merge_llm_health_state(remote, local)
    assert "groq:model-a" not in merged["models"]
    assert "groq" not in merged["providers"]
    assert merged["telemetry"]["observed_failures"] == 1
    assert snapshot_time(merged) == 200.0


def test_health_snapshot_merge_preserves_newer_remote_and_prefers_local_on_tie():
    from scripts.llm_health_state_merge import merge_llm_health_state

    remote = {"updated_at": 300.0, "models": {"remote-model": {}}}
    older = {"updated_at": 200.0, "models": {}}
    assert "remote-model" in merge_llm_health_state(remote, older)["models"]
    same_time_remote = {"updated_at": 300.0, "models": {"stale-model": {}}}
    same_time_local = {"updated_at": 300.0, "models": {}}
    assert merge_llm_health_state(same_time_remote, same_time_local)["models"] == {}



def test_health_snapshot_merge_prunes_removed_inference_provider_records():
    from scripts.llm_health_state_merge import merge_llm_health_state

    remote = {
        "updated_at": 400.0,
        "models": {
            "gemini:gemini-3.8-flash": {"disabled_until": 4102444800},
            "OllamaLocal:qwen3:1.7b": {"disabled_until": 4102444800},
            "openrouter:model-a": {"disabled_until": 4102444800},
        },
        "providers": {
            "Gemini": {"disabled_until": 4102444800},
            "ollama": {"disabled_until": 4102444800},
            "openrouter": {"disabled_until": 4102444800},
        },
    }
    older_local = {
        "updated_at": 300.0,
        "models": {"groq:model-b": {"disabled_until": 4102444800}},
        "providers": {"groq": {"disabled_until": 4102444800}},
    }

    merged = merge_llm_health_state(remote, older_local)

    assert set(merged["models"]) == {"openrouter:model-a"}
    assert set(merged["providers"]) == {"openrouter"}


def test_state_persistence_prunes_removed_provider_records_without_success_events(tmp_path, monkeypatch):
    state = tmp_path / "llm_health.json"
    state.write_text(json.dumps({
        "updated_at": 100.0,
        "models": {
            "gemini:gemini-3.8-flash": {
                "failures": 137, "disabled_until": 4102444800,
                "last_error": "auth", "last_success": 0,
            },
            "OllamaLocal:qwen3:1.7b": {
                "failures": 3, "disabled_until": 4102444800,
                "last_error": "model", "last_success": 0,
            },
            "openrouter:model-a": {
                "failures": 2, "disabled_until": 4102444800,
                "last_error": "rate_limit", "last_success": 0,
            },
        },
        "providers": {
            "Gemini": {"failures": 274, "disabled_until": 4102444800, "last_error": "auth"},
            "ollama": {"failures": 3, "disabled_until": 4102444800, "last_error": "model"},
            "openrouter": {"failures": 3, "disabled_until": 4102444800, "last_error": "quota"},
        },
    }), encoding="utf-8")
    log = tmp_path / "run.log"
    log.write_text("[Light Router] success=Groq:model-b model=groq/model-b attempts=1\n", encoding="utf-8")
    monkeypatch.setattr(persistence, "STATE_PATH", state)
    monkeypatch.setattr(persistence.sys, "argv", ["update_llm_health_state.py", str(log)])

    assert persistence.main() == 0
    payload = json.loads(state.read_text(encoding="utf-8"))

    assert set(payload["models"]) == {"openrouter:model-a"}
    assert set(payload["providers"]) == {"openrouter"}


def test_successful_runtime_event_clears_stale_provider_cooldown_after_remote_merge():
    merged = {
        "models": {
            "gemini:gemini-3.8-flash": {
                "failures": 137, "disabled_until": 4102444800,
                "last_error": "auth", "last_success": 0,
            },
            "openrouter:model-a": {
                "failures": 2, "disabled_until": 4102444800,
                "last_error": "rate_limit", "last_success": 0,
            },
        },
        "providers": {
            "gemini": {"failures": 274, "disabled_until": 4102444800, "last_error": "auth"},
            "openrouter": {"failures": 3, "disabled_until": 4102444800, "last_error": "quota"},
        },
    }
    result = persistence.clear_successful_health_records(
        merged,
        ["[Light Router] success=Gemini:gemini-3.8-flash model=gemini/gemini-3.8-flash attempts=1"],
    )
    assert "gemini:gemini-3.8-flash" not in result["models"]
    assert "gemini" not in result["providers"]
    assert "openrouter:model-a" in result["models"]
    assert "openrouter" in result["providers"]


def test_later_provider_auth_failure_preserves_cooldown_after_success():
    merged = {
        "models": {},
        "providers": {
            "groq": {"failures": 3, "disabled_until": 4102444800, "last_error": "auth"},
        },
    }
    result = persistence.clear_successful_health_records(
        merged,
        [
            "[Light Router] success=Groq:qwen/qwen3.6-27b model=groq/qwen/qwen3.6-27b attempts=1",
            "WARNING src.llm_router_light: Provider quota attempt failed provider=groq model=qwen/qwen3.6-27b exception=QuotaExceeded: HTTP 401 unauthorized",
        ],
    )
    assert "groq" in result["providers"]


def test_cloudflare_workers_ai_daily_quota_persists_provider_cooldown(tmp_path, monkeypatch):
    state = tmp_path / "llm_health.json"
    log = tmp_path / "run.log"
    log.write_text(
        "[Production Circuit] failed=cloudflare-ai:@cf/meta/llama-3.3-70b-instruct-fp8-fast "
        "reason=quota scope=provider: exception=QuotaExceeded provider=cloudflare-ai "
        "model=cloudflare-ai:@cf/meta/llama-3.3-70b-instruct-fp8-fast "
        "Cloudflare Workers AI HTTP 429 free Neurons daily quota exceeded\n"
        "[Quota Cooldown] scope=provider target=cloudflare-ai disabled_until=4102444800.000 "
        "delay_seconds=86400.0 window=daily reason=quota\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(persistence, "STATE_PATH", state)
    monkeypatch.setattr(persistence.sys, "argv", ["update_llm_health_state.py", str(log)])

    assert persistence.main() == 0
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert "cloudflare-ai" in payload["providers"]
    assert payload["providers"]["cloudflare-ai"]["disabled_until"] == 4102444800.0
    assert "cloudflare-ai:@cf/meta/llama-3.3-70b-instruct-fp8-fast" in payload["models"]


def test_kira_trial_quota_persists_provider_trial_cooldown(tmp_path, monkeypatch):
    state = tmp_path / "llm_health.json"
    log = tmp_path / "run.log"
    log.write_text(
        "[Production Circuit] failed=kiraai:kira-mini-1.0 reason=quota scope=provider: "
        "exception=QuotaExceeded provider=kiraai model=kiraai:kira-mini-1.0 "
        "KiraAI kira-mini-1.0 HTTP 429 free trial quota exhausted\n"
        "[Quota Cooldown] scope=provider target=kiraai disabled_until=4102444800.000 "
        "delay_seconds=31536000.0 window=trial reason=quota\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(persistence, "STATE_PATH", state)
    monkeypatch.setattr(persistence.sys, "argv", ["update_llm_health_state.py", str(log)])

    assert persistence.classify(
        "KiraAI kira-mini-1.0 HTTP 429 free trial quota exhausted"
    ) == "quota"
    assert persistence.is_provider_scoped_failure(
        "kiraai:kira-mini-1.0", "quota"
    )
    assert persistence.main() == 0
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert payload["providers"]["kiraai"]["disabled_until"] == 4102444800.0
    assert payload["providers"]["kiraai"]["last_error"] == "quota"


def test_kira_trial_provider_cooldown_survives_success_ordering_until_manual_reset():
    initial = {
        "models": {},
        "providers": {"kiraai": {"disabled_until": 4102444800.0, "last_error": "quota"}},
    }
    trial_cooldown = (
        "[Quota Cooldown] scope=provider target=kiraai disabled_until=4102444800.000 "
        "delay_seconds=31536000.0 window=trial reason=quota"
    )
    success = "[Light Router] success=KiraAI:kira-mini-1.0 model=kira-mini-1.0"

    after_success_then_trial = persistence.clear_successful_health_records(
        initial, [success, trial_cooldown]
    )
    assert "kiraai" in after_success_then_trial["providers"]

    after_trial_then_success = persistence.clear_successful_health_records(
        initial, [trial_cooldown, success]
    )
    assert "kiraai" not in after_trial_then_success["providers"]
