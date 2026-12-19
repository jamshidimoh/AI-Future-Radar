"""Canonical production entrypoint with one unified final editorial portfolio."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, cast

from src.editorial_quality_policy import (
    NORMAL_SCORE_FLOOR,
    PROTECTED_SCORE_FLOOR,
    news_language_ok,
    normal_score_allowed,
    persian_ratio,
    protected_score_allowed,
)
from src.logging_setup import configure_logging
from src.people_bootstrap_contract import people_bootstrap_state_complete
from src.people_watch import filter_people_person_cooldown, item_timestamp
from src.priority_people import is_substantive_priority_interview
from src.publication_contract import unique_candidates
from src.state_io import StateCorruptionError, load_json_state
from src.unified_editorial_selection import (
    _is_genetics_heavy,
    _is_health_medical_heavy,
    load_editorial_contract,
    mission_area,
    select_regular_portfolio,
    source_key,
)

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent
FEEDBACK_PATH = ROOT / "data" / "telegram_feedback.json"
CADENCE_PATH = ROOT / "data" / "publication_state.json"
EDITORIAL_CONTRACT = load_editorial_contract()
MAX_NORMAL_NEWS_SAFETY_CAP = 8
MAX_NORMAL_NEWS_PER_PERIOD = min(
    MAX_NORMAL_NEWS_SAFETY_CAP,
    max(1, int(EDITORIAL_CONTRACT.get("max_posts", MAX_NORMAL_NEWS_SAFETY_CAP) or MAX_NORMAL_NEWS_SAFETY_CAP)),
)
# Special lanes are candidate roles, not independent publication quotas.
MAX_MIND_IDEAS_VOICES_PER_PERIOD = 2
MAX_TECHNICAL_TREND_PER_PERIOD = 2
MAX_VOICES_PERSPECTIVES_PER_PERIOD = 3  # bounded lane allowance within adaptive shared capacity
# Bootstrap is deliberately batched. Other news volume is adaptive, not a fixed three-story quota.
MAX_PEOPLE_BOOTSTRAP_PER_PERIOD = 2
NORMAL_RELATIVE_SCORE_GAP = float(EDITORIAL_CONTRACT.get("normal_relative_score_gap", 15.0))
RANK_WINDOW = int(EDITORIAL_CONTRACT.get("candidate_window", 40))  # default 40 if key absent
PROTECTED_SUMMARY_SCORE_FLOOR = PROTECTED_SCORE_FLOOR
EDU_FIELDS = ("term_a_definition", "term_a_simple", "term_b_definition", "term_b_simple", "relationship", "example", "takeaway")
NEWS_FIELDS = ("title", "summary", "why_it_matters")
GUARD_REASON_ENV = "AI_RADAR_PUBLICATION_GUARD_REASON"
EDUCATION_WINDOWS_TEHRAN = ((5, 7, "morning"), (20, 7, "evening"))
TEHRAN = timezone(timedelta(hours=3, minutes=30))
STRATEGIC_ANALYTICAL_MAX_PER_PERIOD = 2
STRATEGIC_ANALYTICAL_CATEGORIES = {"future", "future_governance", "mind", "mind_cognition"}


def _normalize_people_lane_role(item: dict[str, Any]) -> bool:
    """Keep non-interview leader/person news out of the interview-only People role.

    Discovery marks person-associated stories with people_lane so they can be
    watched and prioritized. That marker alone does not make them a People
    interview. Only vetted priority interviews/leader signals and bootstrap
    records retain the People role; other valid stories must compete as normal
    news and pass the normal importance, language, score and rank checks.
    """
    if not item.get("people_lane") or item.get("people_bootstrap"):
        return False
    if is_substantive_priority_interview(item):
        return False
    item["people_lane"] = False
    item["_people_lane_reclassified_to_normal"] = True
    print(
        "[People Lane Eligibility] reclassified_non_interview=true "
        f"title={str(item.get('title') or '')[:120]}",
        flush=True,
    )
    return True


def _global_news_capacity_reached(
    render_state: dict[str, Any],
    story: dict[str, Any],
    capacity: int = MAX_NORMAL_NEWS_PER_PERIOD,
) -> bool:
    """Enforce the existing cap for non-Golden items; Golden Priority is additive."""
    if str(story.get("content_type") or "").strip().casefold() in {"education", "educational"} or story.get("golden_priority"):
        return False
    try:
        published = max(0, int(render_state.get("news_delivered_count", 0) or 0) - int(render_state.get("golden_priority_delivered_count", 0) or 0))
    except (TypeError, ValueError):
        published = 0
    try:
        final_capacity = max(0, int(capacity))
    except (TypeError, ValueError):
        final_capacity = MAX_NORMAL_NEWS_PER_PERIOD
    return published >= final_capacity


def _portfolio_diversity_block_reason(
    render_state: dict[str, Any],
    story: dict[str, Any],
    *,
    max_genetics: int | None = None,
    max_medical: int | None = None,
) -> str | None:
    """Enforce medical/genetics diversity against confirmed delivery, across all lanes."""
    if str(story.get("content_type") or "").strip().casefold() in {"education", "educational"} or story.get("golden_priority"):
        return None
    if max_genetics is None:
        max_genetics = int(EDITORIAL_CONTRACT.get("max_genetics_per_run", 1))
    if max_medical is None:
        max_medical = int(EDITORIAL_CONTRACT.get("max_health_medical_per_run", 1))
    if _is_health_medical_heavy(story):
        try:
            delivered = max(0, int(render_state.get("medical_health_delivered_count", 0) or 0))
        except (TypeError, ValueError):
            delivered = 0
        if delivered >= max(0, int(max_medical)):
            return "health_medical_portfolio_cap"
    if _is_genetics_heavy(story):
        try:
            delivered = max(0, int(render_state.get("genetics_delivered_count", 0) or 0))
        except (TypeError, ValueError):
            delivered = 0
        if delivered >= max(0, int(max_genetics)):
            return "genetics_portfolio_cap"
    return None


def _golden_priority_run_limit() -> int:
    """Return a conservative per-run Golden cap; malformed config fails closed to two."""
    try:
        from src.golden_priority import load_golden_priority_policy

        value = load_golden_priority_policy().get("per_run_limit", 2)
        return 2 if value is None else max(0, int(value))
    except Exception as exc:
        print(f"[Golden Priority Selection] invalid policy; using fail-safe cap=2: {exc}", flush=True)
        return 2


def _golden_priority_candidates_for_run(candidates, limit: int | None = None):
    """Choose the newest Golden items for this run without reclassifying deferred items."""
    if limit is None:
        limit = _golden_priority_run_limit()
    golden = [item for item in (candidates or []) if item.get("golden_priority")]
    golden.sort(
        key=lambda item: (item_timestamp(item), int(item.get("leader_source_authority", 0) or 0)),
        reverse=True,
    )
    return golden[:max(0, int(limit))]


def _unified_portfolio_select(candidates, max_posts, policy, bootstrap_mode=False):
    """Arbitrate all editorial roles into one final portfolio and replacement buffer."""
    from src.dedup import load_seen, load_source_history

    all_candidates = unique_candidates([x for x in (candidates or []) if str(x.get("content_type") or "").strip().casefold() != "education"])
    # A source/person watch signal is not automatically an interview. Normalize
    # these roles before reserved-slot selection, otherwise a non-interview may
    # consume the People slot and later be rejected by the interview-only gate.
    reclassified_people = sum(_normalize_people_lane_role(item) for item in all_candidates)
    if reclassified_people:
        print(
            f"[People Lane Eligibility] non_interview_reclassified={reclassified_people}",
            flush=True,
        )
    golden_candidates = [x for x in all_candidates if x.get("golden_priority")]
    golden_selected = _golden_priority_candidates_for_run(golden_candidates)
    deferred_golden = len(golden_candidates) - len(golden_selected)
    print(
        f"[Golden Priority Selection] candidates={len(golden_candidates)} selected={len(golden_selected)} "
        f"not_selected_this_run={deferred_golden} per_run_limit={_golden_priority_run_limit()}",
        flush=True,
    )
    selected: list[dict[str, Any]] = list(golden_selected)

    people_bootstrap = [x for x in all_candidates if x.get("people_lane") and x.get("people_bootstrap")]
    people_bootstrap.sort(key=lambda x: (item_timestamp(x), str(x.get("title") or "")), reverse=True)
    if bootstrap_mode and people_bootstrap:
        selected.extend(people_bootstrap[:MAX_PEOPLE_BOOTSTRAP_PER_PERIOD])

    pool = [
        x for x in all_candidates
        if id(x) not in {id(v) for v in selected}
        and not x.get("golden_priority")
    ]

    people_regular = []
    if not bootstrap_mode:
        try:
            source_history_for_people = load_source_history()
        except Exception:
            source_history_for_people = []
        people_pool = [
            x for x in all_candidates
            if x.get("people_lane")
            and not x.get("people_bootstrap")
            and not x.get("golden_priority")
            and is_substantive_priority_interview(x)
        ]
        people_pool, people_blocked = filter_people_person_cooldown(
            people_pool,
            source_history_for_people,
            window=int(EDITORIAL_CONTRACT.get("people_person_cooldown_publications", 8) or 8),
        )
        people_pool = [
            x for x in people_pool
            if is_substantive_priority_interview(x)
        ]
        people_pool.sort(
            key=lambda x: (
                item_timestamp(x),
                int(x.get("leader_source_authority", 0) or 0),
                float(x.get("final_editorial_score", x.get("editorial_score", 0)) or 0),
            ),
            reverse=True,
        )
        if people_pool and (len(selected) - len(golden_selected)) < int(max_posts):
            people_regular.append(people_pool[0])
            selected.append(people_pool[0])
            print(
                f"[People Selection] regular_protected=1 blocked_by_person_cooldown={people_blocked} "
                f"title={str(people_pool[0].get('title') or '')[:120]}",
                flush=True,
            )


    # A normal-run leader/person signal may consume one final slot only when the
    # item is substantive enough to satisfy the protected quality floor.
    protected_pool = [
        x for x in pool
        if not x.get("people_lane")
        and not x.get("golden_priority")
        and (
            x.get("protected_slot")
            or x.get("_rank_is_tier0")
            or is_substantive_priority_interview(x)
        )
    ]
    protected_pool = [
        x for x in protected_pool
        if protected_score_allowed(float(x.get("final_editorial_score", x.get("editorial_score", 0)) or 0))
    ]
    protected_pool.sort(
        key=lambda x: (
            item_timestamp(x),
            int(x.get("leader_source_authority", 0) or 0),
            float(x.get("final_editorial_score", x.get("editorial_score", 0)) or 0),
        ),
        reverse=True,
    )
    protected_limit = max(0, int(policy.get("leader_protected_max", 1) or 1))
    for candidate in protected_pool[:protected_limit]:
        if (len(selected) - len(golden_selected)) >= int(max_posts):
            break
        selected.append(candidate)

    remaining_capacity = max(0, int(max_posts) - (len(selected) - len(golden_selected)))
    replacement_buffer = max(0, int(policy.get("replacement_buffer", 3) or 3))
    target_pool_size = remaining_capacity + replacement_buffer

    pool = [
        x for x in pool
        if id(x) not in {id(v) for v in selected}
        and not x.get("people_lane")
    ]

    # Feed all special-lane candidates into the same allocator. Lane scores are
    # converted to the common 0..100 selection scale only for this arbitration;
    # the lane identity remains visible for audit and downstream formatting.
    for item in pool:
        old_score = item.get("final_editorial_score")
        if old_score is not None:
            item["_portfolio_source_score"] = old_score
        if _is_technical_trend(item):
            item["_portfolio_selection_score"] = float(item.get("technical_trend_score", 0) or 0)
        elif _is_mind_ideas_voices(item):
            item["_portfolio_selection_score"] = float(item.get("mind_editorial_score", 0) or 0)
        elif _is_voices_perspectives(item):
            item["_portfolio_selection_score"] = float(item.get("voices_perspectives_score", 0) or 0)
        else:
            item["_portfolio_selection_score"] = float(item.get("final_editorial_score", item.get("editorial_score", 0)) or 0)
        item["final_editorial_score"] = item["_portfolio_selection_score"]

    try:
        source_history = load_source_history()
    except Exception:
        source_history = []
    try:
        _, history_signatures = load_seen()
    except Exception:
        history_signatures = []

    window_items = int(EDITORIAL_CONTRACT.get("window_runs", 6) or 6) * max(1, int(max_posts))
    recent_history = [
        x for x in source_history
        if str(x.get("content_type") or "").strip().casefold() != "education"
    ][-window_items:]
    window_source_counts = Counter(source_key(x) for x in recent_history)
    window_area_counts = Counter(mission_area(x) for x in recent_history)

    contract = dict(EDITORIAL_CONTRACT)
    contract["max_posts"] = max(1, target_pool_size)
    selected_pool = select_regular_portfolio(
        pool,
        max_posts=max(1, target_pool_size) if pool else 0,
        max_per_source=int(EDITORIAL_CONTRACT.get("max_items_per_source", 2) or 2),
        max_per_type=int(EDITORIAL_CONTRACT.get("max_items_per_content_type", 2) or 2),
        recent_source_counts=dict(window_source_counts),
        contract=contract,
        mission_aware=True,
        strict_relevance=True,
        window_source_counts=dict(window_source_counts),
        window_area_counts=dict(window_area_counts),
        history_signatures=history_signatures,
    )

    # Restore lane-independent score fields and assign deterministic final ranks.
    for item in selected_pool:
        item["final_portfolio_candidate"] = True
        item["portfolio_selection_score"] = float(item.get("_portfolio_selection_score", item.get("final_editorial_score", 0)) or 0)
        if "_portfolio_source_score" in item:
            item["final_editorial_score"] = item["_portfolio_source_score"]
    combined = unique_candidates(selected + selected_pool)
    for idx, item in enumerate(combined, 1):
        item["period_rank"] = idx
        item["publication_rank_assigned"] = True
    normal_rank = 0
    for item in combined:
        if _is_tier0_or_protected(item) or _is_mind_ideas_voices(item) or _is_technical_trend(item) or _is_voices_perspectives(item):
            item["normal_period_rank"] = None
        else:
            normal_rank += 1
            item["normal_period_rank"] = normal_rank

    lane_counts = Counter(
        "people" if x.get("people_lane") else
        "technical" if _is_technical_trend(x) else
        "mind" if _is_mind_ideas_voices(x) else
        "voices" if _is_voices_perspectives(x) else
        "normal"
        for x in combined
    )
    print(
        f"[Unified Portfolio Selection] capacity={max_posts} candidate_window={EDITORIAL_CONTRACT['candidate_window']} "
        f"replacement_buffer={replacement_buffer} protected={sum(1 for x in selected if x.get('protected_slot') or x.get('_rank_is_tier0'))} "
        f"people_bootstrap={sum(1 for x in selected if x.get('people_bootstrap'))} "
        f"candidates={len(combined)} lane_candidates={dict(lane_counts)} "
        f"source_diversity={len({source_key(x) for x in combined})} "
        "mission_aware=true strict_relevance=true",
        flush=True,
    )
    golden_count = len(golden_selected)
    non_golden_non_bootstrap = max(0, len(selected) - golden_count - len(people_bootstrap))
    return combined[:golden_count + len(people_bootstrap) + max(0, int(max_posts) - non_golden_non_bootstrap) + replacement_buffer]


def _is_tier0_or_protected(item):
    return bool(item.get("_rank_is_tier0") or item.get("protected_slot") or item.get("protected_content"))

def _load_cadence() -> dict:
    data = load_json_state(CADENCE_PATH, {}, label="publication cadence state")
    if not isinstance(data, dict):
        data = {}
    return {
        "run_number": int(data.get("run_number", 0)),
        "last_education_run": int(data.get("last_education_run", 0)),
        "last_education_slot": str(data.get("last_education_slot", "")),
        "last_published_news_score": data.get("last_published_news_score"),
        "last_published_normal_news_score": data.get("last_published_normal_news_score", data.get("last_published_news_score")),
        "people_bootstrap": data.get("people_bootstrap", {}) if isinstance(data.get("people_bootstrap", {}), dict) else {},
    }


def _people_bootstrap_evidence_line(state: Any) -> str:
    """Emit closure evidence only when the persisted 30-person state is valid."""
    value = state if isinstance(state, dict) else {}
    baseline = value.get("baseline")
    delivered_people = value.get("delivered_people")
    baseline_names = {
        str(name).strip()
        for name in (baseline.keys() if isinstance(baseline, dict) else [])
        if str(name).strip()
    }
    delivered_names = {
        str(name).strip()
        for name in (delivered_people if isinstance(delivered_people, list) else [])
        if str(name).strip()
    }
    complete = people_bootstrap_state_complete(value)
    status = "complete" if complete else "in_progress"
    bootstrap_at = str(value.get("bootstrap_at") or "")
    return (
        f"[People Bootstrap] status={status} "
        f"delivered={len(delivered_names)}/30 "
        f"baseline={len(baseline_names)}/30 bootstrap_at={bootstrap_at}"
    )


def _save_cadence(state: dict) -> None:
    CADENCE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _tehran_now() -> datetime:
    return datetime.now(timezone.utc).astimezone(TEHRAN)


def _education_slot(now: datetime | None = None) -> str | None:
    now = now or _tehran_now()
    for hour, _, name in EDUCATION_WINDOWS_TEHRAN:
        start = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        end = now.replace(hour=hour + 1, minute=30, second=0, microsecond=0)
        if start <= now <= end:
            return f"{now.date().isoformat()}:{name}"
    return None


def _education_is_due(now: datetime | None, last_slot: str) -> tuple[bool, str | None]:
    slot = _education_slot(now)
    return bool(slot and slot != last_slot), slot


def _record_normalized_score(record: dict) -> float:
    counts = record.get("reaction_counts") or {}
    weights = {"👍": 1.0, "❤️": 1.2, "🔥": 1.5, "🤔": -0.8, "💡": 1.3}
    reaction_score = sum(int(counts.get(emoji, 0)) * weight for emoji, weight in weights.items())
    comments = int(record.get("comment_count", 0) or 0)
    engagement = (reaction_score * 0.8) + (min(comments, 50) * 0.35)
    denominator = max(1, sum(int(v) for v in counts.values()) + comments)
    return max(-1.0, min(1.0, engagement / denominator))


def _profile_score(store: dict, key: str, value: str) -> float:
    scores = [_record_normalized_score(record) for record in (store.get("messages") or {}).values() if record.get(key) == value]
    return max(-1.0, min(1.0, sum(scores) / len(scores))) if scores else 0.0


def _feedback_bonus(store: dict, item: dict) -> float:
    signals = []
    for key in ("source", "content_type", "category", "leader"):
        value = str(item.get(key) or item.get("watch_person") or "").strip()
        if value:
            signals.append(_profile_score(store, key, value))
    return round(max(-5.0, min(5.0, (sum(signals) / len(signals)) * 5.0)), 2) if signals else 0.0


def _persian_ratio(text: str) -> float:
    return persian_ratio(text)


def _rewrite_education_persian(item: dict, llm_call, providers) -> dict:
    payload = {k: str(item.get(k, "")) for k in EDU_FIELDS}
    prompt = """تو ویراستار نهایی یک رسانه تخصصی فارسی درباره هوش مصنوعی و فناوری هستی.
این متن آموزشی را برای انتشار در Telegram به فارسی حرفه‌ای بازنویسی کن.
قواعد قطعی: حداقل ۷۰ درصد متن فارسی باشد؛ معنا، عدد و ادعا تغییر نکند؛ نام افراد/شرکت‌ها/محصولات/مدل‌ها Latin رسمی بماند؛ اصطلاحات تخصصی ضروری English رسمی بمانند؛ آوانویسی فارسی نام خاص ممنوع؛ خروجی فقط JSON معتبر با دقیقاً هفت کلید ورودی باشد."""
    raw, provider = llm_call(prompt, json.dumps(payload, ensure_ascii=False), providers=providers)
    try:
        text = str(raw or "").strip()
        if text.startswith("```"):
            text = "\n".join(text.splitlines()[1:-1]).strip()
        start, end = text.find("{"), text.rfind("}")
        result = json.loads(text[start:end + 1] if start >= 0 and end > start else text)
        if isinstance(result, dict) and all(str(result.get(k, "")).strip() for k in EDU_FIELDS):
            candidate = dict(item)
            candidate.update({k: str(result[k]).strip() for k in EDU_FIELDS})
            ratios = [_persian_ratio(candidate[k]) for k in EDU_FIELDS]
            if min(ratios) >= 0.70:
                candidate["_language_provider"] = provider or "editorial QA"
                return candidate
            print(f"[Education Language Gate] rejected min_ratio={min(ratios):.2f}", flush=True)
    except Exception as exc:
        print(f"[Education Language Gate] rewrite failed: {exc}", flush=True)
        logger.error("Education language rewrite failed: %s", exc, exc_info=True)
    raise RuntimeError("[Education Language Gate] educational prose is not sufficiently Persian")


def _news_language_ok(item: dict) -> bool:
    title = str(item.get("title", ""))
    summary = str(item.get("summary", ""))
    why = str(item.get("why_it_matters", ""))
    ok = news_language_ok(title, summary, why)
    if not ok:
        print("[News Publication Gate] blocked untranslated item: " f"title={persian_ratio(title):.2f} summary={persian_ratio(summary):.2f} why_it_matters={persian_ratio(why):.2f}", flush=True)
    return ok


def _is_mind_ideas_voices(item: dict) -> bool:
    return bool(
        item.get("mind_lane_selected")
        or item.get("protected_editorial_lane") == "mind_ideas_voices"
        or item.get("lane") == "mind_ideas_voices"
    )


def _is_technical_trend(item: dict) -> bool:
    return bool(item.get("technical_trend_lane_selected") or item.get("editorial_lane") == "technical_trend")


def _is_voices_perspectives(item: dict) -> bool:
    return bool(item.get("voices_perspectives_lane_selected") or item.get("editorial_lane") == "voices_perspectives")


def _item_final_score(item: dict) -> float:
    if _is_technical_trend(item):
        try:
            return float(item.get("technical_trend_score", 0.0) or 0.0)
        except (TypeError, ValueError):
            return 0.0
    if _is_mind_ideas_voices(item):
        try:
            return float(item.get("mind_editorial_score", 0.0) or 0.0)
        except (TypeError, ValueError):
            return 0.0
    if _is_voices_perspectives(item):
        try:
            return float(item.get("voices_perspectives_score", 0.0) or 0.0)
        except (TypeError, ValueError):
            return 0.0
    for key in ("final_editorial_score", "leader_story_score", "mission_score", "editorial_score", "score"):
        try:
            value = float(item.get(key, 0) or 0)
            if value:
                return value
        except (TypeError, ValueError):
            pass
    return 0.0


def normal_news_policy_allowed(score: float, previous_normal_score: float | None, normal_rank: int | None) -> bool:
    if normal_rank is None or normal_rank > RANK_WINDOW:
        return False
    return normal_score_allowed(float(score), previous_normal_score)


def _is_tier0_publication_candidate(item: dict) -> bool:
    return bool(item.get("golden_priority")) or is_substantive_priority_interview(item) or bool(
        item.get("critical_ai_incident") and item.get("protected_slot")
    )


def _is_strategic_analytical_signal(item: dict) -> bool:
    classification = item.get("leader_signal_classification") or {}
    if not isinstance(classification, dict):
        return False
    if not (item.get("is_leader_watch") and classification.get("accepted") and classification.get("analytical") and classification.get("context")):
        return False
    category = str(item.get("category") or "").strip().casefold()
    if category not in STRATEGIC_ANALYTICAL_CATEGORIES:
        return False
    try:
        leader_priority = int(item.get("leader_priority", 0) or 0)
    except (TypeError, ValueError):
        leader_priority = 0
    if leader_priority < 8:
        return False
    try:
        source_tier = int(item.get("source_tier", 3) or 3)
    except (TypeError, ValueError):
        source_tier = 3
    if source_tier > 2:
        return False
    source_text = " ".join(str(item.get(key) or "").strip().casefold() for key in ("source", "source_name", "source_type", "source_domain"))
    return not any(marker in source_text for marker in ("reddit", "community"))


def _competitive_normal_candidates(candidates):
    candidates = list(candidates or [])
    regular = [
        x for x in candidates
        if not _is_mind_ideas_voices(x)
        and not _is_technical_trend(x)
        and not _is_voices_perspectives(x)
        and not x.get("_rank_is_tier0")
    ]
    protected = [x for x in candidates if x.get("_rank_is_tier0")]
    if not regular:
        return candidates
    scores = [float(x.get("final_editorial_score", x.get("editorial_score", 0)) or 0.0) for x in regular]
    best = max(scores)
    cutoff = max(float(NORMAL_SCORE_FLOOR), best - NORMAL_RELATIVE_SCORE_GAP)
    score_kept = [x for x in regular if float(x.get("final_editorial_score", x.get("editorial_score", 0)) or 0.0) >= cutoff]
    mission_targeted = [
        x for x in regular
        if str(x.get("mission_selection_reason") or "").startswith("mission_target:")
    ]
    score_kept_ids = {id(x) for x in score_kept}
    kept = score_kept + [x for x in mission_targeted if id(x) not in score_kept_ids]
    print(
        f"[Normal Competitive Gate] candidates={len(regular)} best={best:.2f} cutoff={cutoff:.2f} "
        f"gap={NORMAL_RELATIVE_SCORE_GAP:.1f} kept={len(kept)} dropped={len(regular)-len(kept)} "
        f"mission_targets_preserved={len(kept)-len(score_kept)}",
        flush=True,
    )
    return protected + kept


def _people_bootstrap_quality_allowed(item: dict) -> bool:
    """Bootstrap People items must pass an explicit validation and authority gate."""
    if not item.get("people_bootstrap"):
        return True
    if not item.get("people_bootstrap_validated"):
        return False
    try:
        source_tier = int(item.get("source_tier", 3) or 3)
    except (TypeError, ValueError):
        source_tier = 3
    return source_tier <= 2


def _people_bootstrap_batch(candidates, limit: int = MAX_PEOPLE_BOOTSTRAP_PER_PERIOD):
    people = [item for item in candidates if item.get("people_lane")]
    return sorted(
        people,
        key=lambda item: (item_timestamp(item), str(item.get("title") or "")),
        reverse=True,
    )[:max(0, int(limit))]
    
    
def _bound_runtime_candidates(candidates, max_posts: int, policy: dict):
    candidates = list(candidates or [])
    people = [item for item in candidates if item.get("people_lane")]
    golden = [item for item in candidates if item.get("golden_priority")]
    replacement_buffer = max(0, int(EDITORIAL_CONTRACT.get("replacement_buffer", 0) or 0))
    # Summarization is expensive and provider quotas are finite. Replacement
    # candidates remain in editorial_pool and are summarized lazily only after a
    # selected item fails QA/publication. Do not spend LLM calls on the whole
    # replacement buffer up front.
    voices = [item for item in candidates if _is_voices_perspectives(item) and not item.get("people_lane")][:MAX_VOICES_PERSPECTIVES_PER_PERIOD]
    technical = [item for item in candidates if _is_technical_trend(item) and not item.get("people_lane")][:MAX_TECHNICAL_TREND_PER_PERIOD]
    mind = [item for item in candidates if _is_mind_ideas_voices(item) and not item.get("people_lane")][:MAX_MIND_IDEAS_VOICES_PER_PERIOD]
    non_special = [
        item for item in candidates
        if not item.get("people_lane") and not item.get("golden_priority") and not _is_mind_ideas_voices(item) and not _is_technical_trend(item) and not _is_voices_perspectives(item)
    ]
    protected_limit = max(0, int(policy.get("leader_protected_max", 2) or 0))
    normal_capacity = max(0, int(max_posts or 0))
    replacement_buffer = max(0, int(policy.get("replacement_buffer", EDITORIAL_CONTRACT.get("replacement_buffer", 0)) or 0))
    normal_limit = normal_capacity
    protected = []
    for item in non_special:
        if not item.get("protected_slot"):
            continue
        try:
            score = float(item.get("final_editorial_score", item.get("editorial_score", 0)) or 0)
        except (TypeError, ValueError):
            score = 0.0
        if score >= PROTECTED_SUMMARY_SCORE_FLOOR:
            protected.append(item)
        if len(protected) >= protected_limit:
            break
    normals = [item for item in non_special if item.get("normal_period_rank") is not None][:normal_limit + replacement_buffer]
    # People batches and vetted protected/Tier-0 stories keep their explicit
    # priority. All other roles compete in the same global portfolio order.
    # Grouping normal stories before special roles here used to silently undo
    # period_rank, so a valid Voices/Mind/Technical candidate could be placed
    # behind three normal posts and never reach Telegram's three-post capacity.
    bounded = []
    seen = set()
    for item in people + golden + protected:
        key = id(item)
        if key in seen:
            continue
        seen.add(key)
        bounded.append(item)

    original_order = {id(item): index for index, item in enumerate(candidates)}
    ranked_roles = []
    for item in normals + technical + mind + voices:
        key = id(item)
        if key in seen:
            continue
        seen.add(key)
        ranked_roles.append(item)

    def _global_portfolio_order(item):
        index = original_order.get(id(item), len(original_order))
        try:
            period_rank = int(item.get("period_rank"))
        except (TypeError, ValueError):
            period_rank = 0
        if period_rank > 0:
            return (0, period_rank, index)
        try:
            normal_rank = int(item.get("normal_period_rank"))
        except (TypeError, ValueError):
            normal_rank = 0
        if normal_rank > 0:
            return (1, normal_rank, index)
        return (2, index, index)

    ranked_roles.sort(key=_global_portfolio_order)
    bounded.extend(ranked_roles)
    print(
        f"[Selection Budget Guard] normal={len(normals)} protected={len(protected)} technical_trend={len(technical)} mind_ideas_voices={len(mind)} voices_perspectives={len(voices)} output={len(bounded)} normal_capacity={normal_capacity} normal_limit={normal_limit} technical_quota={MAX_TECHNICAL_TREND_PER_PERIOD} mind_quota={MAX_MIND_IDEAS_VOICES_PER_PERIOD} voices_quota={MAX_VOICES_PERSPECTIVES_PER_PERIOD}",
        flush=True,
    )
    return bounded


def main(*, skip_education: bool = False) -> int:
    configure_logging()
    import main as pipeline_module
    import period_ranked_pipeline as pipeline
    pipeline = cast(Any, pipeline)
    pipeline_module.NORMAL_SCORE_FLOOR = NORMAL_SCORE_FLOOR
    pipeline_module.PROTECTED_SUMMARY_SCORE_FLOOR = PROTECTED_SCORE_FLOOR

    from src.delivery_contract import DeliveryStatus, delivered, policy_blocked, transport_failed
    from src.educational_content import build_educational_item, commit_education_lesson
    from src.educational_telegram_style import format_educational_post
    from src.future_significance import substantive_importance_ok
    from src.llm_router_light import call_llm_with_fallback, get_quality_chain
    from src.production_publication_adapter import publish_production_story
    from src.telegram_feedback import ingest_from_env, load_feedback, register_post, save_feedback
    from src.telegram_single_delivery import send

    cadence = _load_cadence()
    run_number = cadence["run_number"] + 1
    now_tehran = _tehran_now()
    education_due, education_slot = _education_is_due(now_tehran, cadence.get("last_education_slot", ""))
    last_edu_run = int(cadence.get("last_education_run", 0) or 0)
    education_lag = max(0, run_number - last_edu_run) if last_edu_run > 0 else 0
    if education_lag >= 9 and not skip_education:
        print(f"[WARN] [Education Lag] runs_since_last_education={education_lag} last_education_run={last_edu_run}; forcing education_due=True", flush=True)
        education_due = True
        if not education_slot:
            education_slot = f"recovery:{run_number}"
    if skip_education:
        education_due = False
        education_slot = None
    previous_normal_score = cadence.get("last_published_normal_news_score")
    print(f"[Cadence] run={run_number} tehran={now_tehran.isoformat()} normal_news=adaptive_quality_threshold max_normal={MAX_NORMAL_NEWS_PER_PERIOD} relative_gap={NORMAL_RELATIVE_SCORE_GAP} technical_trend=independent max_technical={MAX_TECHNICAL_TREND_PER_PERIOD} mind_ideas_voices=independent max_mind={MAX_MIND_IDEAS_VOICES_PER_PERIOD} voices_perspectives=independent max_voices={MAX_VOICES_PERSPECTIVES_PER_PERIOD} education_due={education_due} education_slot={education_slot} previous_normal_score={previous_normal_score} last_any_news_score={cadence.get('last_published_news_score')}", flush=True)

    store = load_feedback(FEEDBACK_PATH)
    changed = ingest_from_env(FEEDBACK_PATH)
    if changed:
        store = load_feedback(FEEDBACK_PATH)
    print(f"[Telegram Feedback] updates_ingested={changed}", flush=True)

    education_item = None
    if education_due:
        try:
            education_item = build_educational_item()
            if not education_item:
                raise RuntimeError("no educational item could be built")
            ratios = [_persian_ratio(str(education_item.get(k, ""))) for k in EDU_FIELDS]
            if min(ratios) >= 0.70:
                education_item["_language_provider"] = "source-validated"
                print(f"[Education Language Gate] source_validated min_ratio={min(ratios):.2f}; rewrite skipped", flush=True)
            else:
                education_item = _rewrite_education_persian(education_item, call_llm_with_fallback, get_quality_chain())
            print(f"[Education] REQUIRED lesson={education_item.get('education_id')}/{education_item.get('education_total')} slot={education_slot}", flush=True)
        except Exception as exc:
            education_item = None
            print(f"[Education Source Gate] DEFERRED slot={education_slot} reason={exc}; news orchestration continues and slot remains due", flush=True)
            logger.error("Education source gate deferred: %s", exc, exc_info=True)

    def select_with_feedback(items, max_posts, max_per_source, max_per_type, policy):
        people_items = [item for item in items if item.get("people_lane")]
        bootstrap_count = sum(1 for item in people_items if item.get("people_bootstrap"))
        if people_items:
            print(
                f"[People Selection] people_signals={len(people_items)} bootstrap={bootstrap_count} "
                f"quota=bootstrap_only randomization=none batch_cap={MAX_PEOPLE_BOOTSTRAP_PER_PERIOD if bootstrap_count else 'final_portfolio'}"
            )
        started = time.monotonic()
        for item in items:
            bonus = _feedback_bonus(store, item)
            item["audience_feedback_bonus"] = bonus
            item["editorial_score"] = round(float(item.get("editorial_score", 0) or 0) + bonus, 2)
        print(f"[Selection Timing] feedback items={len(items)} elapsed={time.monotonic() - started:.3f}s", flush=True)

        selected = _unified_portfolio_select(
            items,
            max_posts=max_posts,
            policy=policy,
            bootstrap_mode=bool(bootstrap_count),
        )
        print(
            f"[Selection Guard] unified=true selected_queue={len(selected)} "
            f"golden_priority={sum(1 for x in selected if x.get('golden_priority'))} golden_quota_exempt=true "
            f"final_capacity={max_posts} candidate_window={EDITORIAL_CONTRACT['candidate_window']} "
            f"replacement_buffer={EDITORIAL_CONTRACT.get('replacement_buffer', 0)}",
            flush=True,
        )
        return ([education_item] if education_item else []) + selected

    original_summarize = pipeline.summarize_item
    render_state: dict[str, Any] = {"current_type": None, "current_item": None, "education_delivered": False, "news_delivered_count": 0, "golden_priority_delivered_count": 0, "normal_news_delivered_count": 0, "mind_ideas_voices_delivered_count": 0, "technical_trend_delivered_count": 0, "voices_perspectives_delivered_count": 0, "tier0_news_delivered_count": 0, "strategic_analytical_news_delivered_count": 0, "published_news_scores": [], "people_news_delivered_count": 0, "medical_health_delivered_count": 0, "genetics_delivered_count": 0, "delivery_transport_failed": False}

    def summarize_with_education(item):
        if item.get("content_type") == "education":
            print(f"[Education Pipeline] ready for publication: lesson={item.get('education_id')}", flush=True)
            return {"_educational_ready": True}
        result = original_summarize(item)
        if result:
            item.update(result)
            if _is_technical_trend(item):
                item["final_editorial_score"] = float(item.get("technical_trend_score", 0) or 0)
                lane = "technical_trend"
            elif _is_mind_ideas_voices(item):
                item["final_editorial_score"] = float(item.get("mind_editorial_score", 0) or 0)
                lane = "mind_ideas_voices"
            elif _is_voices_perspectives(item):
                item["final_editorial_score"] = float(item.get("voices_perspectives_score", 0) or 0)
                lane = "voices_perspectives"
            else:
                item["final_editorial_score"] = _item_final_score(item)
                lane = "strategic_analytical" if _is_strategic_analytical_signal(item) else "normal"
            print(f"[Fallback] publishable candidate prepared lane={lane} global_rank={item.get('period_rank')} normal_rank={item.get('normal_period_rank')} mind_score={item.get('mind_editorial_score')} technical_score={item.get('technical_trend_score')} voices_score={item.get('voices_perspectives_score')} score={item.get('final_editorial_score')}: {str(item.get('title',''))[:120]}", flush=True)
            return result
        item["_publication_blocked"] = True
        print(f"[Fallback] translation/QA failed; candidate blocked: {str(item.get('title',''))[:120]}", flush=True)
        return None

    original_format_post = pipeline.format_post

    def format_with_education(item, source_name, link, **kwargs):
        render_state["current_type"] = item.get("content_type")
        render_state["current_item"] = item
        return format_educational_post(item) if item.get("content_type") == "education" else original_format_post(item, source_name, link, **kwargs)

    original_mark = pipeline.mark_as_seen
    last_delivery = {"outcome": None, "meta": None}
    # Publication policy and Telegram delivery must be one serialized critical
    # section: otherwise concurrent callbacks can all pass the capacity check
    # before any successful send updates news_delivered_count, or send after a
    # preceding 429 exhausted its retry budget.
    publication_lock = threading.RLock()

    def _ledger(story, outcome):
        meta = outcome.as_dict()
        item = story
        if meta.get("message_id") is not None:
            item["telegram_chat_id"] = meta.get("chat_id")
            item["telegram_message_id"] = meta.get("message_id")
            if item.get("content_type") == "education":
                education_id = int(item.get("education_id", 0) or 0)
                item["publication_identity"] = f"education:{education_id}"
                item["title"] = item.get("title") or f"Education lesson {education_id}"
            register_post(store, meta, item)
            if item.get("content_type") != "education":
                score = _item_final_score(item)
                render_state["published_news_scores"].append(score)
                is_people = bool(item.get("people_lane"))
                # People bootstrap deliberately has no global editorial score.
                # Never let its synthetic 0.0 baseline overwrite the real news
                # quality baseline used by the regular publication lane.
                if not is_people:
                    cadence["last_published_news_score"] = score
                is_mind = _is_mind_ideas_voices(item)
                is_technical = _is_technical_trend(item)
                is_voices = _is_voices_perspectives(item)
                is_tier0 = _is_tier0_publication_candidate(item)
                is_strategic = _is_strategic_analytical_signal(item)
                render_state["news_delivered_count"] += 1
                if item.get("golden_priority"):
                    render_state["golden_priority_delivered_count"] += 1
                if _is_health_medical_heavy(item):
                    render_state["medical_health_delivered_count"] += 1
                if _is_genetics_heavy(item):
                    render_state["genetics_delivered_count"] += 1
                if is_people:
                    render_state["people_news_delivered_count"] += 1
                elif not is_mind and not is_technical and not is_voices and not is_tier0:
                    cadence["last_published_normal_news_score"] = score
                if is_mind:
                    render_state["mind_ideas_voices_delivered_count"] += 1
                elif is_technical:
                    render_state["technical_trend_delivered_count"] += 1
                elif is_voices:
                    render_state["voices_perspectives_delivered_count"] += 1
                elif is_tier0:
                    render_state["tier0_news_delivered_count"] += 1
                else:
                    render_state["normal_news_delivered_count"] += 1
                if is_strategic:
                    render_state["strategic_analytical_news_delivered_count"] += 1
                lane = "people" if is_people else ("mind_ideas_voices" if is_mind else ("technical_trend" if is_technical else ("voices_perspectives" if is_voices else ("tier0" if is_tier0 else "normal"))))
                print(f"[Publication Ledger] message_id={meta.get('message_id')} lane={lane} published_news_score={score} normal_baseline={cadence.get('last_published_normal_news_score')} global_rank={item.get('period_rank')} normal_rank={item.get('normal_period_rank')} mind_rank={item.get('mind_period_rank')} technical_rank={item.get('technical_trend_period_rank')} voices_rank={item.get('voices_period_rank')}", flush=True)
            else:
                render_state["education_delivered"] = True

    def mark_with_telegram(item, seen_hashes, seen_signatures, source_history=None):
        outcome = last_delivery.get("outcome")
        if outcome is not None and outcome.message_id is not None:
            item["telegram_chat_id"] = outcome.chat_id
            item["telegram_message_id"] = outcome.message_id
        if item.get("content_type") == "education" and outcome is not None and outcome.message_id is not None:
            commit_education_lesson(int(item.get("education_id", 0)))
            cadence["last_education_run"] = run_number
            cadence["last_education_slot"] = education_slot or f"run:{run_number}"
            return item
        return original_mark(item, seen_hashes, seen_signatures, source_history)

    def policy(story):
        current_type = story.get("content_type")
        if render_state["delivery_transport_failed"]:
            return transport_failed("telegram_transport_unavailable", retryable=False)
        if current_type == "education":
            return delivered({"message_id": None})
        diversity_reason = _portfolio_diversity_block_reason(render_state, story)
        if diversity_reason:
            print(
                f"[Editorial Balance Gate] blocked={diversity_reason} "
                f"title={str(story.get('title', ''))[:120]}",
                flush=True,
            )
            return policy_blocked(diversity_reason)
        # Fail-safe normalization also covers candidates introduced by late
        # refill/recovery after the initial portfolio has already been ranked.
        # A non-interview person-associated story falls through to the normal
        # publication gates instead of being blocked by the People interview gate.
        _normalize_people_lane_role(story)
        # Production-only final importance gate. Ranking can identify relevant
        # candidates, but only consequential items should consume a Telegram slot.
        # The check runs after summarization so it evaluates the actual publication
        # text/evidence rather than discovery metadata alone.
        if (
            os.getenv("RADAR_PRODUCTION_MODE", "0").strip().lower() in {"1", "true", "yes"}
            and not story.get("people_lane")
            and not story.get("golden_priority")
            and not substantive_importance_ok(story)
        ):
            print(
                f"[Editorial Importance Gate] blocked candidate: {str(story.get('title', ''))[:120]}",
                flush=True,
            )
            return policy_blocked("editorial_importance_gate")
        is_people = bool(story.get("people_lane"))
        if _global_news_capacity_reached(render_state, story):
            return policy_blocked("final_news_capacity_exhausted")
        is_mind = _is_mind_ideas_voices(story)
        is_technical = _is_technical_trend(story)
        is_voices = _is_voices_perspectives(story)
        priority_person = _is_tier0_publication_candidate(story)
        strategic_analytical = _is_strategic_analytical_signal(story)
        if is_people:
            if story.get("people_bootstrap") and not _people_bootstrap_quality_allowed(story):
                return policy_blocked("people_bootstrap_quality_gate")
            if not story.get("people_bootstrap") and not is_substantive_priority_interview(story):
                return policy_blocked("people_quality_gate")
            if not _news_language_ok(story):
                return policy_blocked("news_language_gate")
            score = _item_final_score(story)
            print(f"[Publication Policy] PUBLISH PEOPLE person={story.get('person_name') or story.get('watch_person') or story.get('leader')} score={score} quota_exempt=true cap=none")
            return delivered({"message_id": None})
        if is_voices:
            if not _news_language_ok(story):
                return policy_blocked("news_language_gate")
            score = _item_final_score(story)
            print(f"[Publication Policy] PUBLISH voices_perspectives voices_rank={story.get('voices_period_rank')} score={score} normal_floor=not_applied normal_rank=None independent_lane=true", flush=True)
            return delivered({"message_id": None})
        if is_mind:
            if not _news_language_ok(story):
                return policy_blocked("news_language_gate")
            score = _item_final_score(story)
            print(f"[Publication Policy] PUBLISH mind_ideas_voices mind_rank={story.get('mind_period_rank')} score={score} normal_floor=not_applied normal_rank=None independent_lane=true", flush=True)
            return delivered({"message_id": None})
        if is_technical:
            if not _news_language_ok(story):
                return policy_blocked("news_language_gate")
            score = _item_final_score(story)
            print(f"[Publication Policy] PUBLISH technical_trend tech_rank={story.get('technical_trend_period_rank')} score={score} normal_floor=not_applied normal_rank=None independent_lane=true", flush=True)
            return delivered({"message_id": None})
        if strategic_analytical and not story.get("golden_priority") and render_state["strategic_analytical_news_delivered_count"] >= STRATEGIC_ANALYTICAL_MAX_PER_PERIOD:
            return policy_blocked("strategic_analytical_lane_exhausted")
        if not priority_person and render_state["normal_news_delivered_count"] >= MAX_NORMAL_NEWS_PER_PERIOD:
            return policy_blocked("normal_quota_exhausted")
        if not _news_language_ok(story):
            return policy_blocked("news_language_gate")
        score = _item_final_score(story)
        global_rank = int(story.get("period_rank", 999) or 999)
        normal_rank = story.get("normal_period_rank")
        normal_rank = int(normal_rank) if normal_rank is not None else None
        if priority_person:
            if not story.get("golden_priority") and not protected_score_allowed(score):
                return policy_blocked(f"tier0_score_policy_blocked:{score}<floor:{PROTECTED_SCORE_FLOOR}")
            print(f"[Publication Policy] PUBLISH TIER0 interview/quote global_rank={global_rank} tier0_rank={story.get('tier0_rank')} score={score} quality_floor={PROTECTED_SCORE_FLOOR} quota_exempt=true", flush=True)
            return delivered({"message_id": None})
        if normal_rank is None or normal_rank > RANK_WINDOW:
            return policy_blocked(f"normal_rank_outside_window:{normal_rank}")
        if strategic_analytical:
            print(f"[Publication Policy] PUBLISH STRATEGIC_ANALYTICAL normal_rank={normal_rank} score={score} ranking_floor=not_applied lane_cap={STRATEGIC_ANALYTICAL_MAX_PER_PERIOD} quota_counted=true", flush=True)
            return delivered({"message_id": None})
        baseline = previous_normal_score
        if not normal_news_policy_allowed(score, baseline, normal_rank):
            return policy_blocked(f"normal_score_policy_blocked:{score}<floor:{NORMAL_SCORE_FLOOR}")
        print(f"[Publication Policy] PUBLISH normal_rank={normal_rank} score={score} previous_normal={previous_normal_score}", flush=True)
        return delivered({"message_id": None})

    def transport(story):
        text = story.get("_rendered_text", "")
        image_url = story.get("_rendered_image_url", "")
        source_link = str(story.get("link") or story.get("url") or "")
        os.environ.pop(GUARD_REASON_ENV, None)
        return send(text, image_url=image_url, source_link=source_link)

    def delivery_and_capture(text, image_url="", source_link=""):
        # The policy check, Telegram send, and successful-send ledger update are
        # serialized together so every call observes the latest global count and
        # any earlier transport-failure state before it can send another message.
        with publication_lock:
            item = render_state.get("current_item") or {}
            item["_rendered_text"] = text
            item["_rendered_image_url"] = image_url
            if source_link:
                item["link"] = source_link
            outcome = publish_production_story(item, policy=policy, transport=transport, ledger=_ledger)
            last_delivery["outcome"] = outcome
            last_delivery["meta"] = outcome.as_dict()
            if outcome.status in {DeliveryStatus.DELIVERY_FAILED_RETRYABLE, DeliveryStatus.DELIVERY_FAILED_PERMANENT}:
                render_state["delivery_transport_failed"] = True
                print(f"[Telegram Delivery] transport failure; stopping further publication attempts reason={outcome.reason}", flush=True)
            elif outcome.status is not DeliveryStatus.DELIVERED:
                print(f"[Publication Contract] candidate rejected reason={outcome.reason}; continuing to next ranked candidate", flush=True)
            return outcome

    hooks = {"select_editorial": select_with_feedback, "summarize_item": summarize_with_education, "format_post": format_with_education, "mark_as_seen": mark_with_telegram, "send_to_telegram_safe": delivery_and_capture}
    try:
        pipeline.main(hooks=hooks)
    finally:
        globals()["_NEWS_PIPELINE_COMPLETED"] = True

    save_feedback(store, FEEDBACK_PATH)
    pipeline_people_result = getattr(pipeline_module, "PEOPLE_BOOTSTRAP_RESULT", None)
    if isinstance(pipeline_people_result, dict):
        cadence["people_bootstrap"] = pipeline_people_result
    cadence["run_number"] = run_number
    print(_people_bootstrap_evidence_line(cadence.get("people_bootstrap")), flush=True)
    _save_cadence(cadence)
    if education_due and not render_state["education_delivered"]:
        print(f"[Education Contract] deferred: educational Telegram post was not confirmed; slot={education_slot} remains due for retry", flush=True)
    print(f"[Production Contract] final_news={render_state['news_delivered_count']} final_capacity={MAX_NORMAL_NEWS_PER_PERIOD + render_state['golden_priority_delivered_count']} normal_capacity={MAX_NORMAL_NEWS_PER_PERIOD} normal_news={render_state['normal_news_delivered_count']} people={render_state['people_news_delivered_count']} technical_trend={render_state['technical_trend_delivered_count']} mind_ideas_voices={render_state['mind_ideas_voices_delivered_count']} voices_perspectives={render_state['voices_perspectives_delivered_count']} tier0_news={render_state['tier0_news_delivered_count']} golden_priority={render_state['golden_priority_delivered_count']} golden_priority_quota_exempt=true strategic_analytical={render_state['strategic_analytical_news_delivered_count']} lane_quotas=selection_roles_only normal_score_floor={NORMAL_SCORE_FLOOR} education={'confirmed' if render_state['education_delivered'] else ('deferred' if education_due else 'not_due')}", flush=True)
    print(f"[Telegram Feedback] stored_messages={len(store.get('messages', {}))}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except StateCorruptionError as exc:
        logger.error("[STATE] %s", exc, exc_info=True)
        raise SystemExit(1) from exc

