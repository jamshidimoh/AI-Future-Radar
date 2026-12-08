"""Dynamic, evidence-backed production ordering for free LLM deployments."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = ROOT / "config" / "free_model_registry.yaml"
RUNTIME_REGISTRY_PATH = ROOT / "artifacts" / "free_model_registry.runtime.yaml"

_PROVIDER_ORDER = {"groq": 0, "cloudflare-ai": 1, "nararouter": 2, "openrouter": 3, "kiraai": 4, "huggingface": 5}
_BLOCKED_OPENROUTER_IDS = {
    "openrouter/free",
    "openrouter/auto",
    # Media-generation models must not enter the structured editorial text chain.
    "google/lyria-3-clip-preview",
    "google/lyria-3-pro-preview",
}
NARA_DEFAULT_MODEL = "auto/bynara"


def _read(path: Path) -> dict:
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return value if isinstance(value, dict) else {}
    except (OSError, yaml.YAMLError):
        return {}


def _runtime_is_fresh(data: dict) -> bool:
    meta = data.get("runtime", {}) if isinstance(data, dict) else {}
    stamp = str(meta.get("generated_at", "")).strip()
    if not stamp:
        return False
    try:
        generated = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return False
    age_hours = (datetime.now(timezone.utc) - generated.astimezone(timezone.utc)).total_seconds() / 3600.0
    stale_after = float(data.get("registry", {}).get("stale_after_hours", 72) or 72)
    return 0 <= age_hours <= stale_after


def _load() -> dict:
    runtime = _read(RUNTIME_REGISTRY_PATH)
    if _runtime_is_fresh(runtime) and isinstance(runtime.get("registry"), dict):
        return runtime
    return _read(REGISTRY_PATH)


def _credential_available(env_name: str | None, env: dict[str, str] | None = None) -> bool:
    source = env if env is not None else os.environ
    return bool(env_name and source.get(str(env_name).strip()))


def _provider_runtime_available(provider: dict) -> bool:
    return provider.get("credential_valid") is not False


def _nara_free_tier_enabled() -> bool:
    """Require an explicit free-plan assertion and the documented free auto route."""
    confirmed = os.getenv("NARAROUTER_FREE_TIER_CONFIRMED", "0").strip() == "1"
    model = os.getenv("NARA_MODEL", NARA_DEFAULT_MODEL).strip() or NARA_DEFAULT_MODEL
    return bool(confirmed and os.getenv("NARAROUTER_API_KEY", "").strip() and model == NARA_DEFAULT_MODEL)


def _kira_free_trial_enabled() -> bool:
    """Kira's free allowance applies only to Kira-prefixed models, not partner models."""
    return bool(
        os.getenv("KIRAAI_FREE_TRIAL_CONFIRMED", "0").strip() == "1"
        and os.getenv("KIRAAI_API_KEY", "").strip()
    )


def _blocked_model_id(family: str, model_id: str) -> bool:
    return family == "openrouter" and model_id.strip().casefold() in _BLOCKED_OPENROUTER_IDS


def _quality_score(model: dict) -> float:
    try:
        explicit = model.get("quality_score")
        if explicit is not None:
            return round(float(explicit), 3)
        base = float(model.get("base_quality", 0) or 0)
        fit = float(model.get("task_fit", 0) or 0)
    except (TypeError, ValueError):
        return 0.0
    return round(base * 0.80 + fit * 0.20, 3)


def _routing_key(entry: dict) -> tuple:
    family = str(entry.get("family") or "").strip().casefold()
    return (_PROVIDER_ORDER.get(family, 99), -_quality_score(entry), int(entry.get("priority", 9999) or 9999), str(entry.get("id", "")))


def discovered_candidates() -> list[dict]:
    data = _load().get("runtime", {})
    rows = data.get("discovery_candidates", []) if isinstance(data, dict) else []
    return list(rows) if isinstance(rows, list) else []


def canonical_entries() -> list[dict]:
    data = _load().get("registry", {})
    rows: list[dict] = []
    for provider in data.get("providers", []) or []:
        family = str(provider.get("family", "")).strip().lower()
        credential_env = provider.get("credential_env")
        account_id_env = provider.get("account_id_env")
        if (
            not _credential_available(credential_env)
            or (account_id_env and not _credential_available(account_id_env))
            or not _provider_runtime_available(provider)
            or (family == "kiraai" and not _kira_free_trial_enabled())
        ):
            continue
        for model in provider.get("models", []) or []:
            if not isinstance(model, dict) or model.get("enabled", True) is False:
                continue
            model_id = str(model.get("id") or "").strip()
            if not model_id or _blocked_model_id(family, model_id):
                continue
            if family == "kiraai" and not model_id.startswith("kira-"):
                continue
            if int(model.get("priority", 9999)) >= 1000:
                continue
            if data.get("require_free", True) and model.get("free") is not True:
                continue
            if data.get("require_chat", True) and model.get("chat_capable") is not True:
                continue
            if data.get("require_json_capability", True) and model.get("json_capable") is not True:
                continue
            row = dict(model)
            row["family"] = family
            row["credential_env"] = credential_env
            if account_id_env:
                row["account_id_env"] = account_id_env
            row["deployment_id"] = f"{family}:{row['id']}"
            row["quality_score"] = _quality_score(row)
            if row["quality_score"] <= 0:
                continue
            rows.append(row)

    known_ids = {row["id"] for row in rows}
    for candidate in discovered_candidates():
        if not isinstance(candidate, dict):
            continue
        model_id = str(candidate.get("id") or "").strip()
        family = str(candidate.get("family") or "").strip().casefold()
        if not model_id or model_id in known_ids or _blocked_model_id(family, model_id):
            continue
        # These providers have account/trial-specific free-plan gates and do not
        # participate in the generic dynamic discovery bridge. Keep their routes
        # solely in the audited canonical registry to prevent stale discoveries
        # from reintroducing paid partner models or an arbitrary Nara model.
        if family in {"kiraai", "nararouter"}:
            continue
        if candidate.get("free") is not True or candidate.get("chat_capable") is not True:
            continue
        # Dynamic discovery metadata is not sufficient for production JSON.
        if candidate.get("json_capable") is not True:
            continue
        score = _quality_score(candidate)
        if score < 50:
            continue
        env_name = {"openrouter": "OPENROUTER_API_KEY", "kiraai": "KIRAAI_API_KEY", "groq": "GROQ_API_KEY", "huggingface": "HF_TOKEN"}.get(family)
        if not _credential_available(env_name):
            continue
        row = dict(candidate)
        row["credential_env"] = env_name
        row["deployment_id"] = f"{family}:{row['id']}"
        row["quality_score"] = score
        row["priority"] = int(row.get("priority", 1000))
        rows.append(row)

    return sorted(rows, key=_routing_key)


def _interleave_provider_families(entries: list[dict]) -> list[dict]:
    """Interleave provider families while preserving quality order per family."""
    groups: dict[str, list[dict]] = {}
    for entry in entries:
        family = str(entry.get("family") or "").strip().casefold() or "unknown"
        groups.setdefault(family, []).append(entry)
    families = sorted(groups, key=lambda family: (_PROVIDER_ORDER.get(family, 99), family))
    result: list[dict] = []
    while True:
        progressed = False
        for family in families:
            bucket = groups.get(family) or []
            if bucket:
                result.append(bucket.pop(0))
                progressed = True
        if not progressed:
            break
    return result


def ranked_entries() -> list[dict]:
    from src.free_model_service import get_intelligence
    ranked = sorted(get_intelligence().rank(canonical_entries()), key=_routing_key)
    return _interleave_provider_families(ranked)


def model_capability(model_id: str) -> dict:
    for entry in canonical_entries():
        if entry.get("id") == model_id:
            return entry
    for entry in discovered_candidates():
        if entry.get("id") == model_id:
            return entry
    return {}


def _kiraai_call(router, system_prompt, user_content, model):
    key = os.getenv("KIRAAI_API_KEY")
    if not _kira_free_trial_enabled() or not str(model).startswith("kira-"):
        raise router.QuotaExceeded("KiraAI is disabled unless the Kira free-trial gate is confirmed and the model is Kira-prefixed")
    if not key:
        return None
    payload = {"model": model, "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_content}], "max_tokens": 700, "temperature": 0.15}
    if model_capability(model).get("response_format"):
        payload["response_format"] = {"type": "json_object"}
    response = requests.post("https://kiraai.vn/api/v1/chat/completions", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, json=payload, timeout=10)
    if response.status_code in (401, 402, 403, 404, 429):
        raise router.QuotaExceeded(f"KiraAI {model}: HTTP {response.status_code} {response.text[:500]}")
    response.raise_for_status()
    choices = response.json().get("choices") or []
    if not choices:
        raise ValueError("KiraAI response has no choices")
    message = choices[0].get("message") or {}
    content = message.get("content") if isinstance(message, dict) else None
    if content is None:
        raise ValueError("KiraAI response content not found")
    return content


def _litellm_model_name(entry: dict) -> str:
    family = str(entry["family"]).lower()
    model_id = str(entry["id"])
    if family == "openrouter":
        return f"openrouter/{model_id}"
    if family == "groq":
        return f"groq/{model_id}"
    if family in {"kiraai", "cloudflare-ai"}:
        return f"openai/{model_id}"
    raise ValueError(f"Unsupported LiteLLM provider family: {family}")


def _nara_deployment(order: int) -> dict:
    model = os.getenv("NARA_MODEL", NARA_DEFAULT_MODEL).strip()
    return {
        "model_name": f"radar-production-{order}",
        "litellm_params": {"model": f"openai/{model}", "api_key": os.getenv("NARAROUTER_API_KEY", "").strip(), "api_base": "https://router.bynara.id/v1", "timeout": 8, "order": 1},
        "model_info": {"id": f"nararouter:{model}", "quality_score": 62.0, "provider_family": "nararouter", "rank": order, "response_format": False},
    }


def build_litellm_model_list() -> list[dict]:
    """Translate ranked registry and the independent Nara free lane into deployments."""
    rows: list[dict] = []
    for entry in ranked_entries():
        env_name = str(entry.get("credential_env") or "").strip()
        api_key = os.getenv(env_name, "").strip()
        if not api_key:
            continue
        params = {"model": _litellm_model_name(entry), "api_key": api_key, "timeout": 8, "order": 1}
        if entry.get("family") == "kiraai":
            params["api_base"] = "https://kiraai.vn/api/v1"
        elif entry.get("family") == "cloudflare-ai":
            account_env = str(entry.get("account_id_env") or "CLOUDFLARE_ACCOUNT_ID")
            account_id = os.getenv(account_env, "").strip()
            if not account_id:
                continue
            params["api_base"] = (
                f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1"
            )
            params["timeout"] = 12
        rows.append({
            "model_name": "",
            "litellm_params": params,
            "model_info": {
                "id": entry["deployment_id"],
                "quality_score": entry["quality_score"],
                "provider_family": entry["family"],
                "rank": 0,
                "response_format": bool(entry.get("response_format")),
                "health_recovery_probe": bool(entry.get("_health_recovery_probe")),
            },
        })

    if _nara_free_tier_enabled():
        first_nara_index = next((i for i, row in enumerate(rows) if row["model_info"]["provider_family"] != "groq"), len(rows))
        rows.insert(first_nara_index, _nara_deployment(0))

    for order, row in enumerate(rows, start=1):
        row["model_name"] = f"radar-production-{order}"
        row["model_info"]["rank"] = order
    return rows


def build_production_chain(router):
    chain: list[tuple[str, object]] = []
    max_runtime_candidates = int(_load().get("registry", {}).get("max_runtime_candidates", 18) or 18)
    for entry in ranked_entries()[:max_runtime_candidates]:
        family = entry["family"]
        model_id = entry["id"]
        if family == "groq":
            fn = lambda sp, uc, m=model_id: router._groq(sp, uc, m)
        elif family == "openrouter":
            fn = lambda sp, uc, m=model_id: router._openrouter(sp, uc, m)
        elif family == "kiraai":
            fn = lambda sp, uc, m=model_id: _kiraai_call(router, sp, uc, m)
        elif family == "cloudflare-ai":
            fn = lambda sp, uc, m=model_id: router._cloudflare_ai(sp, uc, m)
        else:
            continue
        display_family = {
            "openrouter": "OpenRouter",
            "kiraai": "KiraAI",
            "groq": "Groq",
            "cloudflare-ai": "Cloudflare-AI",
        }.get(family, family.title())
        chain.append((f"{display_family}:{model_id}", fn))

    if _nara_free_tier_enabled():
        nara_model = NARA_DEFAULT_MODEL
        insert_at = next((i for i, (name, _) in enumerate(chain) if not name.startswith("Groq:")), len(chain))
        chain.insert(insert_at, (f"NaraRouter:{nara_model}", lambda sp, uc, m=nara_model: router._nara(sp, uc, m)))

    if os.getenv("RADAR_ENABLE_HF_FALLBACK", "0").strip().lower() in {"1", "true", "yes"} and _credential_available("HF_TOKEN"):
        chain.append(("HuggingFace", router._huggingface))
    if not chain:
        raise RuntimeError("No credentialed trusted production LLM model is available")
    return chain
