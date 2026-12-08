"""Production LLM router with deterministic registry-driven failover."""
from __future__ import annotations

import concurrent.futures
import logging
import os
import re
import sys
import threading
import time

import requests

logger = logging.getLogger(__name__)

_CALL_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="llm-call")

class QuotaExceeded(Exception):
    """Provider-side quota, auth, permission, or availability failure."""

_DISABLED: set[str] = set()
_DISABLED_FAMILIES: set[str] = set()
_MODEL_DISABLED_UNTIL: dict[str, float] = {}
_MODEL_DISABLED_REASON: dict[str, str] = {}
_STATE_LOCK = threading.RLock()
_CHAIN_CACHE = None
_CHAIN_CACHE_KEY = None
_PRODUCTION_POLICY_APPLIED = False
_PRODUCTION_CIRCUIT_BREAKER_INSTALLED = False
_PRODUCTION_CIRCUIT_OPEN = False
_LITELLM_ROUTER = None
_LITELLM_ROUTER_KEY = None
_PROVIDER_TIMEOUTS = {"Groq:": 8.0, "Cloudflare-AI:": 12.0, "NaraRouter:": 8.0, "OpenRouter:": 7.0, "KiraAI:": 8.0, "HuggingFace": 5.0}
_REQUEST_TIMEOUT = 10
_ROUTER_BUDGET_SECONDS = float(os.getenv("RADAR_ROUTER_BUDGET_SECONDS", "10") or 10)
_MAX_TRANSIENT_RETRIES = 1
_MODEL_COOLDOWN_SECONDS = {
    "quota": 12.0,
    "model": 45.0,
    "transient": 10.0,
    "other": 15.0,
    # Empty/malformed inference responses are usually a model/deployment
    # incompatibility. Quarantine them long enough to avoid burning the
    # provider's shared free quota on every story in the same production run.
    "invalid_response": 3600.0,
}
NARA_DEFAULT_MODEL = "auto/bynara"

class ProductionQualityChain(list):
    """Marker type for the registry-produced production chain."""

def _provider_family(name: str) -> str:
    return str(name or "").split(":", 1)[0].strip().casefold()

def _provider_credential_available(name: str) -> bool:
    family = _provider_family(name)
    if family == "cloudflare-ai":
        return bool(os.getenv("CLOUDFLARE_API_TOKEN") and os.getenv("CLOUDFLARE_ACCOUNT_ID"))
    if family == "nararouter":
        configured_model = os.getenv("NARA_MODEL", NARA_DEFAULT_MODEL).strip() or NARA_DEFAULT_MODEL
        return bool(
            os.getenv("NARAROUTER_API_KEY")
            and os.getenv("NARAROUTER_FREE_TIER_CONFIRMED", "0").strip() == "1"
            and configured_model == NARA_DEFAULT_MODEL
        )
    if family == "kiraai":
        return bool(
            os.getenv("KIRAAI_API_KEY")
            and os.getenv("KIRAAI_FREE_TRIAL_CONFIRMED", "0").strip() == "1"
        )
    env = {"groq":"GROQ_API_KEY","openrouter":"OPENROUTER_API_KEY","huggingface":"HF_TOKEN"}.get(family)
    return bool(os.getenv(env)) if env else False

def _extract_message(payload: dict):
    choices = payload.get("choices") or []
    if not choices: raise QuotaExceeded("LLM response has no choices")
    choice = choices[0] if isinstance(choices[0], dict) else {}
    message = choice.get("message") or {}
    if isinstance(message, dict) and message.get("content") is not None: return message["content"]
    if choice.get("text") is not None: return choice["text"]
    raise QuotaExceeded("LLM response content not found")

def _groq(system_prompt, user_content, model, *, output_mode="native"):
    key = os.getenv("GROQ_API_KEY")
    if not key: return None
    payload = {"model":model,"messages":[{"role":"system","content":system_prompt},{"role":"user","content":user_content}],"max_completion_tokens":850,"stream":False,"temperature":0.15}
    if output_mode == "native": payload["response_format"] = {"type":"json_object"}
    if model.startswith("qwen/"): payload.update({"reasoning_effort":"none","reasoning_format":"hidden"})
    elif model.startswith("openai/gpt-oss"): payload["reasoning_effort"] = "low"
    r = requests.post("https://api.groq.com/openai/v1/chat/completions",headers={"Authorization":f"Bearer {key}","Content-Type":"application/json"},json=payload,timeout=_REQUEST_TIMEOUT)
    if r.status_code in (401,402,403,404,429): raise QuotaExceeded(f"Groq {model}: HTTP {r.status_code} {r.text[:400]}")
    r.raise_for_status(); return _extract_message(r.json())

def _cloudflare_ai(system_prompt, user_content, model, *, output_mode="native"):
    """Call Cloudflare Workers AI through its OpenAI-compatible account endpoint."""
    token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    if not token or not account_id:
        return None
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "max_tokens": 850,
        "temperature": 0.15,
    }
    from src.free_model_registry import model_capability

    if output_mode == "native" and model_capability(model).get("response_format"):
        payload["response_format"] = {"type": "json_object"}
    endpoint = (
        f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions"
    )
    response = requests.post(
        endpoint,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=_REQUEST_TIMEOUT + 2,
    )
    if response.status_code in (401, 402, 403, 404, 429, 503):
        raise QuotaExceeded(
            f"Cloudflare Workers AI {model}: HTTP {response.status_code} {response.text[:800]}"
        )
    response.raise_for_status()
    return _extract_message(response.json())


def _nara(system_prompt, user_content, model=None):
    key = os.getenv("NARAROUTER_API_KEY")
    if not key or os.getenv("NARAROUTER_FREE_TIER_CONFIRMED", "0").strip() != "1":
        return None
    selected_model = (model or os.getenv("NARA_MODEL") or NARA_DEFAULT_MODEL).strip()
    if selected_model != NARA_DEFAULT_MODEL:
        raise QuotaExceeded("NaraRouter fallback accepts only the confirmed free auto/bynara route")
    payload = {"model":selected_model,"messages":[{"role":"system","content":system_prompt},{"role":"user","content":user_content}],"max_tokens":900,"temperature":0.15}
    r = requests.post("https://router.bynara.id/v1/chat/completions",headers={"Authorization":f"Bearer {key}","Content-Type":"application/json"},json=payload,timeout=8)
    if r.status_code in (401,402,403,404,429,503): raise QuotaExceeded(f"NaraRouter {selected_model}: HTTP {r.status_code} {r.text[:800]}")
    r.raise_for_status(); return _extract_message(r.json())

def _openrouter_supports_response_format(model: str) -> bool:
    from src.free_model_registry import model_capability
    return bool(model_capability(model).get("response_format"))

def _openrouter(system_prompt, user_content, model, *, output_mode="native"):
    key = os.getenv("OPENROUTER_API_KEY")
    if not key: return None
    payload = {"model":model,"messages":[{"role":"system","content":system_prompt},{"role":"user","content":user_content}],"max_tokens":850,"temperature":0.15}
    if output_mode == "native" and _openrouter_supports_response_format(model): payload["response_format"]={"type":"json_object"}
    r = requests.post("https://openrouter.ai/api/v1/chat/completions",headers={"Authorization":f"Bearer {key}","Content-Type":"application/json","HTTP-Referer":"https://github.com/jamshidimoh/AI-Future-Radar","X-Title":"AI Future Radar"},json=payload,timeout=_REQUEST_TIMEOUT)
    if r.status_code in (401,403,404,429): raise QuotaExceeded(f"OpenRouter {model}: HTTP {r.status_code} {r.text[:800]}")
    if r.status_code == 402: raise QuotaExceeded(f"OpenRouter {model}: HTTP 402 account_limit {r.text[:800]}")
    r.raise_for_status(); return _extract_message(r.json())

def _hf_price_is_free(item):
    if item.get("free") is True: return True
    p=item.get("pricing") or {}
    try: return float(p.get("input",-1)) == 0 and float(p.get("output",-1)) == 0
    except (TypeError,ValueError): return False

def _discover_hf_models():
    try:
        token=os.getenv("HF_TOKEN"); headers={"Authorization":f"Bearer {token}"} if token else {}
        r=requests.get("https://router.huggingface.co/v1/models",headers=headers,timeout=10)
        if r.status_code in (401,403): raise QuotaExceeded(f"HF discovery unauthorized: HTTP {r.status_code}")
        r.raise_for_status(); payload=r.json(); rows=payload.get("data",payload if isinstance(payload,list) else [])
        return [x for x in rows if isinstance(x,dict) and x.get("id")]
    except QuotaExceeded: raise
    except Exception as exc:
        logger.warning("Hugging Face model discovery failed: %s", exc, exc_info=True)
        return []

def _select_hf_model(models=None):
    rows=list(models) if isinstance(models,list) else _discover_hf_models(); free=[m for m in rows if isinstance(m,dict) and _hf_price_is_free(m)]
    explicit=(os.getenv("HF_MODEL") or "").strip()
    if explicit and any(m.get("id")==explicit for m in free): return explicit
    if not free: raise QuotaExceeded("No zero-price Hugging Face chat model is currently available")
    preferred=[m for m in free if "qwen" in str(m.get("id","")).lower()]
    return str((preferred or free)[0].get("id"))

def _huggingface(system_prompt,user_content):
    token=os.getenv("HF_TOKEN")
    if not token: return None
    from huggingface_hub import InferenceClient
    model=_select_hf_model(); response=InferenceClient(token=token,provider="auto",timeout=8.0).chat.completions.create(model=model,messages=[{"role":"system","content":system_prompt},{"role":"user","content":user_content}],max_tokens=850)
    return response.choices[0].message.content

def _chain_key():
    return tuple(os.getenv(x,"") for x in (
        "GROQ_API_KEY", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID",
        "NARAROUTER_API_KEY", "OPENROUTER_API_KEY", "KIRAAI_API_KEY", "HF_TOKEN",
    )) + (
        os.getenv("RADAR_ENABLE_OPENROUTER_FREE_ROUTER", "0"),
        os.getenv("RADAR_ENABLE_HF_FALLBACK", "0"),
        os.getenv("NARA_MODEL", NARA_DEFAULT_MODEL),
        os.getenv("NARAROUTER_FREE_TIER_CONFIRMED", "0"),
        os.getenv("KIRAAI_FREE_TRIAL_CONFIRMED", "0"),
    )

def get_quality_chain():
    global _CHAIN_CACHE,_CHAIN_CACHE_KEY
    key=_chain_key()
    if _CHAIN_CACHE is not None and key == _CHAIN_CACHE_KEY: return ProductionQualityChain(_CHAIN_CACHE)
    from src.free_model_registry import build_production_chain
    chain=build_production_chain(sys.modules[__name__]); _CHAIN_CACHE=list(chain); _CHAIN_CACHE_KEY=key
    print("[Light Router] chain="+", ".join(n for n,_ in chain),flush=True); return ProductionQualityChain(_CHAIN_CACHE)

def _litellm_model_list():
    from src.free_model_registry import build_litellm_model_list
    return build_litellm_model_list()

def _get_litellm_router():
    global _LITELLM_ROUTER,_LITELLM_ROUTER_KEY
    if os.getenv("RADAR_USE_LITELLM","1").strip().lower() in {"0","false","no","off"}: return None
    model_list=_litellm_model_list()
    if not model_list: return None
    key=tuple((x["model_info"]["id"],x["litellm_params"]["model"]) for x in model_list)
    if _LITELLM_ROUTER is not None and key == _LITELLM_ROUTER_KEY: return _LITELLM_ROUTER
    try:
        from litellm import Router
        _LITELLM_ROUTER=Router(model_list=model_list,num_retries=0,retry_after=0,timeout=8,allowed_fails=1,cooldown_time=45,enable_pre_call_checks=True,fallbacks=[]); _LITELLM_ROUTER_KEY=key
        print("[LiteLLM Router] deployments="+", ".join(x["model_info"]["id"] for x in model_list),flush=True); return _LITELLM_ROUTER
    except Exception as exc:
        logger.error("LiteLLM router initialization failed provider=litellm model=%s exception=%s", ",".join(x["model_info"]["id"] for x in model_list), type(exc).__name__, exc_info=True)
        print(f"[LiteLLM Router] initialization_failed={type(exc).__name__}: {exc}",flush=True); return None

def _nara_response_adapter(system_prompt,user_content,deployment_id,*,max_tokens=700,timeout=8):
    model=deployment_id.split(":",1)[1] if ":" in deployment_id else NARA_DEFAULT_MODEL; key=os.getenv("NARAROUTER_API_KEY")
    if not _provider_credential_available(deployment_id):
        raise QuotaExceeded("NaraRouter free-tier gate or credential is unavailable")
    if model != NARA_DEFAULT_MODEL:
        raise QuotaExceeded("NaraRouter direct adapter accepts only the confirmed free auto/bynara route")
    payload={"model":model,"messages":[{"role":"system","content":system_prompt},{"role":"user","content":user_content}],"max_tokens":max_tokens,"temperature":0.15}
    response=requests.post("https://router.bynara.id/v1/chat/completions",headers={"Authorization":f"Bearer {key}","Content-Type":"application/json"},json=payload,timeout=timeout)
    if response.status_code in (401,402,403,404,429,503): raise QuotaExceeded(f"NaraRouter {model}: HTTP {response.status_code} {response.text[:500]}")
    response.raise_for_status(); data=response.json(); content=_extract_message(data)
    class Message: pass
    class Choice: pass
    class Response: pass
    out=Response(); out.model=data.get("model",model); msg=Message(); msg.content=content; choice=Choice(); choice.message=msg; out.choices=[choice]; return out

def _call_direct_deployment(litellm_router,deployment,system_prompt,user_content,*,max_tokens=None,timeout=8):
    if max_tokens is None:
        max_tokens = max(256, int(os.getenv("RADAR_LLM_MAX_TOKENS", "1000") or 1000))
    deployment_id=str(deployment.get("model_info",{}).get("id") or "")
    deployment_family = _provider_family(deployment_id)
    if deployment_family in {"nararouter", "kiraai"} and not _provider_credential_available(deployment_id):
        raise QuotaExceeded(f"{deployment_family} free-plan confirmation or credential is unavailable")
    if deployment_family == "kiraai":
        model_id = deployment_id.split(":", 1)[1] if ":" in deployment_id else ""
        if not model_id.startswith("kira-"):
            raise QuotaExceeded("KiraAI free trial permits only Kira-owned kira- models")
    if deployment_family=="nararouter": return _nara_response_adapter(system_prompt,user_content,deployment_id,max_tokens=max_tokens,timeout=timeout)
    kwargs={"model":deployment["model_name"],"messages":[{"role":"system","content":system_prompt},{"role":"user","content":user_content}],"timeout":timeout,"max_tokens":max_tokens,"temperature":0.15}
    use_json_mode = bool(deployment.get("model_info",{}).get("response_format"))
    if use_json_mode:
        kwargs["response_format"]={"type": "json_object"}
    # Groq GPT-OSS exposes reasoning separately. Explicitly suppress it so
    # LiteLLM reliably receives the final assistant content for editorial JSON.
    if _provider_family(deployment_id) == "groq" and "/gpt-oss-" in deployment_id.lower():
        kwargs["include_reasoning"] = False
    try:
        return litellm_router.completion(**kwargs)
    except Exception as exc:
        # Groq GPT-OSS currently rejects otherwise-valid JSON-mode requests with
        # json_validate_failed on some editorial prompts. The summarizer already
        # has a strict JSON extractor, so retry once without provider-side JSON mode.
        if use_json_mode and _provider_family(deployment_id) == "groq" and "json_validate_failed" in str(exc).lower() and "/gpt-oss-" in deployment_id.lower():
            kwargs.pop("response_format", None)
            print(f"[Groq JSON Recovery] response_format_disabled deployment={deployment_id}", flush=True)
            return litellm_router.completion(**kwargs)
        raise

def _failure_class(message: str) -> str:
    text = str(message or "").lower()
    # Kira free-trial quota is a one-time promotional allowance, not a daily
    # renewable bucket. Keep it distinct from wallet billing and generic 429s
    # so production can persist a long provider-level cooldown.
    if "kiraai" in text and re.search(
        r"free.?trial.{0,50}(?:quota|limit|exhaust|deplet|used)|"
        r"(?:quota|limit|exhaust|deplet|used).{0,50}free.?trial",
        text,
        re.I,
    ):
        return "quota"
    # A successful HTTP response with no assistant content is not a transient
    # network error. Persist it as a model-scoped incompatibility and avoid
    # repeatedly spending scarce free-tier requests on the same deployment.
    if re.search(r"response has no content|content not found|no choices|empty response", text, re.I):
        return "invalid_response"
    # Billing/wallet failures are not transient rate limits. Keep the entire
    # provider family disabled for the remainder of this run instead of retrying
    # sibling models or reopening them during mission-coverage recovery.
    if re.search(
        r"\b402\b|vnd_balance_exhausted|insufficient.{0,40}(wallet|balance|quota)|"
        r"(?:wallet|balance).{0,40}(?:zero|empty|exhausted|insufficient)",
        text,
        re.I,
    ):
        return "billing"
    # Some provider accounts are unavailable until the user completes an external
    # account-linking requirement. Treat this as a family-scoped auth problem,
    # not a model-specific 403, so mission recovery does not repeat the same call.
    if re.search(r"telegram_required|join the required telegram|relink at /settings", text, re.I):
        return "auth"
    if "401" in text or "unauthorized" in text or "invalid api" in text or "authentication" in text:
        return "auth"
    if "cloudflare workers ai" in text and re.search(r"\b403\b", text):
        return "auth"
    # The registry can legitimately contain a Hugging Face credential while no
    # zero-price chat model is currently available. This is a per-run provider
    # availability failure, not an individual-model quota; stop re-probing it.
    if re.search(r"no zero-price.{0,100}(?:model|available)|no .{0,60}zero-price.{0,100}available", text, re.I):
        return "unavailable"
    if "no deployments available" in text or "router exhausted" in text or "production llm circuit exhausted" in text:
        return "transient"
    if "429" in text or "rate limit" in text or "too many requests" in text:
        return "quota"
    if "timeout" in text or "timed out" in text:
        return "transient"
    if "403" in text or "404" in text or "not found" in text:
        return "model"
    return "other"


def _provider_quota_is_family_scoped(family: str, reason: str, message: str) -> bool:
    if reason in {"auth", "billing"}:
        return True
    if (
        reason == "unavailable"
        and family == "huggingface"
        and re.search(r"no zero-price.{0,100}(?:model|available)|no .{0,60}zero-price.{0,100}available", message, re.I)
    ):
        return True
    if reason != "quota":
        return False
    # Groq's published RPD/TPD/TPM ceilings are attached to individual model
    # IDs. A full daily allowance for GPT-OSS must not block Qwen (and vice
    # versa), so quota exhaustion is always deployment-scoped for Groq.
    if family == "groq":
        return False
    if family == "cloudflare-ai":
        # Workers AI free Neurons are account-wide; exhausting the daily
        # allocation must stop every model on this Cloudflare account.
        return True
    if family == "kiraai":
        # The Kira trial is an account-level, one-time allowance. Partner
        # models are excluded from this chain; a trial exhaustion blocks the
        # provider rather than retrying sibling Kira models.
        return re.search(
            r"free.?trial.{0,50}(?:quota|limit|exhaust|deplet|used)|"
            r"(?:quota|limit|exhaust|deplet|used).{0,50}free.?trial",
            message,
            re.I,
        ) is not None
    if family == "openrouter":
        # The free-model daily request ceiling is shared by the API key. A
        # per-minute cap is a short window and must not create a long provider
        # cooldown; it is handled by bounded Retry-After recovery instead.
        return re.search(
            r"free-models-per-day|daily.{0,20}(?:quota|limit)|requests?/day|account_limit|x-ratelimit-remaining.{0,20}0|\b402\b",
            message,
            re.I,
        ) is not None
    return (
        family in {"nararouter", "kiraai"}
        and re.search(r"\b402\b|account_limit|requests?/day|daily|free.*tier|balance|wallet|vnd", message, re.I) is not None
    )

def _model_is_disabled(name:str)->bool:
    with _STATE_LOCK: until=_MODEL_DISABLED_UNTIL.get(name,0.0)
    return until>time.monotonic()

def _disable(name:str,reason:str):
    with _STATE_LOCK:
        _DISABLED.add(name)
        _MODEL_DISABLED_UNTIL[name] = time.monotonic() + _MODEL_COOLDOWN_SECONDS.get(reason, _MODEL_COOLDOWN_SECONDS["other"])
        _MODEL_DISABLED_REASON[name] = reason



def reset_recoverable_cooldowns() -> int:
    """Clear only expired or explicitly transient model cooldowns.

    Quota/rate-limit cooldowns represent a provider's actual free allowance
    window. Clearing them during mission recovery would retry a model before
    its published reset and burn more of a capped free pool. Those entries stay
    disabled until their monotonic reset deadline has elapsed.
    """
    cleared = 0
    now = time.monotonic()
    with _STATE_LOCK:
        for name, reason in list(_MODEL_DISABLED_REASON.items()):
            until = _MODEL_DISABLED_UNTIL.get(name, 0.0)
            if reason in {"quota", "rate_limit"} and until > now:
                continue
            if reason not in {"quota", "rate_limit", "transient"}:
                continue
            _DISABLED.discard(name)
            _MODEL_DISABLED_UNTIL.pop(name, None)
            _MODEL_DISABLED_REASON.pop(name, None)
            cleared += 1
    if cleared:
        print(f"[Recovery Router] reset_recoverable_cooldowns={cleared}", flush=True)
    return cleared

def _should_disable_provider(message:str)->bool:
    return re.search(r"\b401\b|unauthorized|authentication failed|invalid api|\b403\b|\b404\b|\b503\b",str(message or "").lower()) is not None

def _litellm_router_disabled()->bool:
    with _STATE_LOCK: return bool(_DISABLED_FAMILIES)

def _call_litellm(system_prompt,user_content):
    global _PRODUCTION_CIRCUIT_OPEN
    with _STATE_LOCK:
        _circuit_open = _PRODUCTION_CIRCUIT_OPEN
    if _circuit_open:
        print("[Production Circuit] open=true reason=prior_provider_exhaustion", flush=True)
        return None,None
    router=_get_litellm_router()
    if router is None: return None,None
    model_list=_litellm_model_list(); deadline=time.monotonic()+_ROUTER_BUDGET_SECONDS
    local_models:set[str]=set(); local_families:set[str]=set(); last_error=None; availability_failures=0
    for deployment in model_list:
        deployment_id=str(deployment.get("model_info",{}).get("id") or ""); family=_provider_family(deployment_id)
        if deployment_id in local_models or family in local_families: continue
        if family in _DISABLED_FAMILIES or _model_is_disabled(deployment_id): continue
        remaining=deadline-time.monotonic()
        if remaining<=0: print("[LiteLLM Router] budget_exhausted=1",flush=True); break
        try:
            token_budget = max(256, int(os.getenv("RADAR_LLM_MAX_TOKENS", "1000") or 1000))
            response=_call_direct_deployment(router,deployment,system_prompt,user_content,max_tokens=token_budget,timeout=max(0.5,min(8.0,remaining)))
            content=getattr(response.choices[0].message,"content",None) if getattr(response,"choices",None) else None
            if not content: raise ValueError("LiteLLM response has no content")
            selected=str(getattr(response,"model",deployment_id)); print(f"[LiteLLM Router] success={deployment_id} model={selected}",flush=True); return content,deployment_id
        except Exception as exc:
            last_error=exc; message=str(exc); reason=_failure_class(message); local_models.add(deployment_id)
            logger.warning(
                "LiteLLM provider attempt failed provider=%s model=%s exception=%s: %s",
                family,
                deployment_id,
                type(exc).__name__,
                exc,
                exc_info=True,
            )
            print(
                f"[LiteLLM Router] failed={deployment_id}: exception={type(exc).__name__} "
                f"provider={family} model={deployment_id} {exc}",
                flush=True,
            )
            _disable(deployment_id,reason)
            if reason in {"auth", "quota", "transient", "model"}:
                availability_failures += 1
            if _provider_quota_is_family_scoped(family,reason,message):
                local_families.add(family)
                with _STATE_LOCK: _DISABLED_FAMILIES.add(family)
    if last_error is not None:
        print(f"[LiteLLM Router] exhausted={type(last_error).__name__}: {last_error}",flush=True)
        if availability_failures > 0 or "no deployments available" in str(last_error).lower():
            with _STATE_LOCK:
                _PRODUCTION_CIRCUIT_OPEN = True
            print(
                f"[Production Circuit] open=true provider_exhaustion=1 availability_failures={availability_failures}",
                flush=True,
            )
    return None,None

def call_llm_with_fallback(system_prompt,user_content,providers=None):
    global _PRODUCTION_CIRCUIT_OPEN
    canonical_chain = providers is None or isinstance(providers,ProductionQualityChain)
    production_mode = os.getenv("RADAR_PRODUCTION_MODE", "0").strip().lower() in {"1", "true", "yes"}
    with _STATE_LOCK:
        _circuit_open = _PRODUCTION_CIRCUIT_OPEN
    if canonical_chain and production_mode and _PRODUCTION_CIRCUIT_BREAKER_INSTALLED and _circuit_open:
        raise QuotaExceeded("Production LLM circuit open: provider routing exhausted")
    if canonical_chain and production_mode and _PRODUCTION_CIRCUIT_BREAKER_INSTALLED:
        result, provider = _call_litellm(system_prompt, user_content)
        if result:
            print(f"[Production Router Bridge] success={provider}", flush=True)
            return result, provider
        raise QuotaExceeded("Production LLM circuit exhausted without usable provider response")
    if canonical_chain:
        providers=get_quality_chain()
    deadline=time.monotonic()+_ROUTER_BUDGET_SECONDS; local_models:set[str]=set(); local_families:set[str]=set(); last_error=None
    for name,fn in providers:
        family=_provider_family(name)
        if name in local_models or family in local_families or family in _DISABLED_FAMILIES or _model_is_disabled(name) or not _provider_credential_available(name): continue
        remaining=deadline-time.monotonic()
        if remaining<=0: break
        future=_CALL_EXECUTOR.submit(fn,system_prompt,user_content)
        try:
            result=future.result(timeout=_provider_timeout(name,remaining))
            if result: print(f"[Light Router] success={name}",flush=True); return result,name
        except concurrent.futures.TimeoutError:
            last_error=TimeoutError(f"{name}: provider timeout"); local_models.add(name); _disable(name,"transient")
            logger.warning(
                "Provider attempt timed out provider=%s model=%s exception=TimeoutError",
                family,
                name,
                exc_info=True,
            )
        except QuotaExceeded as exc:
            last_error=exc; reason=_failure_class(str(exc)); local_models.add(name)
            logger.warning(
                "Provider quota attempt failed provider=%s model=%s exception=%s: %s",
                family,
                name,
                type(exc).__name__,
                exc,
                exc_info=True,
            )
            if _provider_quota_is_family_scoped(family,reason,str(exc)):
                local_families.add(family)
                with _STATE_LOCK: _DISABLED_FAMILIES.add(family)
            _disable(name,reason)
        except Exception as exc:
            last_error=exc; local_models.add(name); _disable(name,_failure_class(str(exc)))
            logger.warning(
                "Provider attempt failed provider=%s model=%s exception=%s: %s",
                family,
                name,
                type(exc).__name__,
                exc,
                exc_info=True,
            )
        finally:
            if future.done(): future.cancel()
    if last_error is not None: raise last_error
    return None,None

def _provider_timeout(name:str,remaining:float)->float:
    for prefix,limit in _PROVIDER_TIMEOUTS.items():
        if name.startswith(prefix): return max(0.1,min(remaining,limit))
    return max(0.1,min(remaining,4.0))

