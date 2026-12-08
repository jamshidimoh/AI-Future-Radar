from pathlib import Path

import src.free_model_registry as registry
import src.llm_router_light as router
from src.production_router_policy import _is_provider_auth, _is_provider_quota

ROOT = Path(__file__).resolve().parents[1]


def test_nara_is_independent_fallback(monkeypatch):
    monkeypatch.setenv("NARAROUTER_API_KEY", "test-nara")
    monkeypatch.setenv("NARAROUTER_FREE_TIER_CONFIRMED", "1")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter")
    monkeypatch.delenv("KIRAAI_API_KEY", raising=False)
    names = [name for name, _ in registry.build_production_chain(router)]
    assert any(name.startswith("NaraRouter:") for name in names)


def test_nara_uses_openai_compatible_endpoint(monkeypatch):
    monkeypatch.setenv("NARAROUTER_API_KEY", "test-nara")
    monkeypatch.setenv("NARAROUTER_FREE_TIER_CONFIRMED", "1")
    seen = {}

    class Response:
        status_code = 200
        text = '{"ok":true}'

        def json(self):
            return {"model": "auto/bynara", "choices": [{"message": {"content": '{"ok":true}'}}]}

        def raise_for_status(self):
            return None

    def post(url, **kwargs):
        seen["url"] = url
        seen["kwargs"] = kwargs
        return Response()

    monkeypatch.setattr(router.requests, "post", post)
    assert router._nara("system", "user", "auto/bynara") == '{"ok":true}'
    assert seen["url"] == "https://router.bynara.id/v1/chat/completions"


def test_json_generation_failure_does_not_disable_provider():
    message = "Failed to generate JSON. failed_generation=max completion tokens reached"
    assert not _is_provider_auth(message)
    assert not _is_provider_quota(message)



def test_nara_telegram_required_is_provider_level_auth_failure():
    message = (
        "NaraRouter auto/bynara: HTTP 403 "
        "{'type':'forbidden','message':'telegram_required: Join the required "
        "Telegram group/channel and relink at /settings to continue.'}"
    )
    assert _is_provider_auth(message)


def test_nara_model_permission_403_is_not_misclassified_as_provider_auth():
    message = "Groq qwen/qwen3.6-27b: HTTP 403 model_permission_blocked_project"
    assert not _is_provider_auth(message)

def test_nara_telegram_required_is_persisted_as_provider_auth_not_model_error():
    import scripts.update_llm_health_state as health_state

    # Exercise the production log shape; this must be treated as an account-level
    # authentication failure before generic HTTP 403/model-error classification.
    line = (
        '[Production Circuit] failed=nararouter:auto/bynara reason=auth scope=provider: '
        'exception=QuotaExceeded provider=nararouter model=nararouter:auto/bynara '
        'NaraRouter auto/bynara: HTTP 403 '
        '{"error":{"type":"forbidden","message":"telegram_required: Join the required '
        'Telegram group/channel and relink at /settings to continue."}}'
    )
    assert health_state.classify(line) == "auth"
    events = list(health_state._iter_events([line]))
    assert events == [("nararouter:auto/bynara", "failure", "auth", False)]




def test_nara_is_not_added_when_free_tier_confirmation_is_missing(monkeypatch):
    monkeypatch.setenv("NARAROUTER_API_KEY", "test-nara")
    monkeypatch.delenv("NARAROUTER_FREE_TIER_CONFIRMED", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    names = [name for name, _ in registry.build_production_chain(router)]
    assert not any(name.startswith("NaraRouter:") for name in names)


def test_nara_custom_paid_model_is_not_admitted_to_free_fallback(monkeypatch):
    monkeypatch.setenv("NARAROUTER_API_KEY", "test-nara")
    monkeypatch.setenv("NARAROUTER_FREE_TIER_CONFIRMED", "1")
    monkeypatch.setenv("NARA_MODEL", "gpt-6.1-sol")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    names = [name for name, _ in registry.build_production_chain(router)]
    assert not any(name.startswith("NaraRouter:") for name in names)


def test_nara_daily_free_quota_is_provider_scoped_but_minute_limit_is_not():
    assert router._provider_quota_is_family_scoped(
        "nararouter", "quota", "HTTP 429 daily token quota exhausted: tokens per day"
    )
    assert not router._provider_quota_is_family_scoped(
        "nararouter", "quota", "HTTP 429 rate_limited: retry after 60 seconds"
    )



def test_nara_direct_adapter_fails_closed_without_free_tier_confirmation(monkeypatch):
    monkeypatch.setenv("NARAROUTER_API_KEY", "test-nara")
    monkeypatch.delenv("NARAROUTER_FREE_TIER_CONFIRMED", raising=False)
    assert router._nara("system", "user", "auto/bynara") is None


def test_nara_direct_adapter_rejects_custom_paid_model(monkeypatch):
    monkeypatch.setenv("NARAROUTER_API_KEY", "test-nara")
    monkeypatch.setenv("NARAROUTER_FREE_TIER_CONFIRMED", "1")
    try:
        router._nara("system", "user", "gpt-6.1-sol")
    except router.QuotaExceeded as exc:
        assert "only the confirmed free auto/bynara route" in str(exc)
    else:
        raise AssertionError("A custom Nara model must not bypass the free-route gate")


def test_provider_credential_check_requires_explicit_free_plan_gates(monkeypatch):
    monkeypatch.setenv("NARAROUTER_API_KEY", "test-nara")
    monkeypatch.setenv("KIRAAI_API_KEY", "test-kira")
    monkeypatch.delenv("NARAROUTER_FREE_TIER_CONFIRMED", raising=False)
    monkeypatch.delenv("KIRAAI_FREE_TRIAL_CONFIRMED", raising=False)
    assert not router._provider_credential_available("NaraRouter:auto/bynara")
    assert not router._provider_credential_available("KiraAI:kira-mini-1.0")
