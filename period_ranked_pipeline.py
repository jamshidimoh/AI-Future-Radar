"""Production adapter: bounded global period ranking.

The module owns the final ranking calculation while delegating normal portfolio
construction to the unified editorial selection contract. Policy classifications
(Tier-0/protected), model-release detection, and person detection remain
independent metadata; they do not receive additive score bonuses here.
"""
from __future__ import annotations

import difflib
import logging
import time

import main as _pipeline
from src.dedup import load_seen
from src.editorial_score_v2 import is_major_ai_product_release, is_strategic_leader_statement
from src.event_identity import compare_events
from src.logging_setup import configure_logging
from src.model_release_priority import model_release_bonus
from src.priority_people import priority_people_features
from src.protected_editorial_lane import choose_additive_candidate
from src.protected_story_identity import probable_same_story
from src.publication_guard import LEDGER_PATH, _canonical_url, _load_records, _normalized_title, _semantic_conflict
from src.publication_index import cached_publication_index
from src.semantic_dedup import get_story_signature
from src.story_gate import _technology_relevant
from src.technical_trend_lane import choose_technical_trend_candidate
from src.topic_repetition_guard import filter_history_topic_repetition
from src.typesafe_judgment import rerank_candidates
from src.unified_editorial_selection import (
    _is_genetics_heavy,
    _is_health_medical_heavy,
    freshness_score,
    load_editorial_contract,
    mission_area,
    select_regular_portfolio,
)
from src.voices_perspectives_lane import choose_voices_candidate

logger = logging.getLogger(__name__)

REGULAR_SAME_STORY_THRESHOLD = 0.82
EDITORIAL_WEIGHT = 0.75
SIGNAL_WEIGHT = 0.25
_PROTECTED_ACTIVITY_TERMS = (
    "announce", "announced", "announces", "launch", "launched", "launching",
    "release", "released", "releases", "unveil", "unveiled", "introduce", "introduced",
    "acquire", "acquired", "acquisition", "investment", "invested", "funding",
    "partnership", "appoint", "appointed", "raises", "raised", "founded", "initiative",
    "research project", "product", "model", "platform",
)
_PROTECTED_TECH_TERMS = (
    "artificial intelligence", " ai ", "machine learning", "deep learning", "llm", "agi",
    "openai", "anthropic", "deepmind", "nvidia", "meta ai", "google ai", "microsoft ai",
    "xai", "gpt", "claude", "gemini", "qwen", "llama", "reasoning model", "foundation model",
    "frontier model", "ai agent", "agentic ai", "robotics", "humanoid", "physical ai",
    "ai safety", "ai security", "ai governance", "ai policy", "ai regulation", "ai chip",
    "gpu", "npu", "tpu", "quantum computing", "quantum ai", "bci", "neurotechnology",
    "هوش مصنوعی", "یادگیری ماشین", "مدل زبانی", "رباتیک", "کوانتوم",
)


def _base_editorial_score(item):
    for key in ("radar_composite_score", "editorial_score_pre_signal", "final_editorial_score", "editorial_score", "score"):
        try:
            value = float(item.get(key, 0) or 0)
            if value:
                return value
        except (TypeError, ValueError):
            continue
    return 0.0


def canonical_rank_score(item):
    editorial = _base_editorial_score(item)
    signal = float(item.get("signal_score", 0) or 0)
    base_score = round(editorial * EDITORIAL_WEIGHT + signal * SIGNAL_WEIGHT, 2)
    try:
        coverage_bonus = max(0.0, min(1.5, float(item.get("mission_coverage_bonus", 0) or 0)))
    except (TypeError, ValueError):
        coverage_bonus = 0.0
    return round(base_score + coverage_bonus, 2)


def _base_score(item):
    return canonical_rank_score(item)


def _is_protected_publication_story(item):
    return bool(item.get("protected_slot"))


def _prepare_rank_features(items):
    for item in items:
        # Product launches and consequential leader statements should survive the
        # bounded ranking window without becoming protected/Tier-0 publications.
        item["major_ai_product_release"] = bool(is_major_ai_product_release(item))
        item["strategic_ai_leader_statement"] = bool(is_strategic_leader_statement(item))
        model_bonus = model_release_bonus(item)
        people, _person_tier0, people_bonus = priority_people_features(item)
        protected = _is_protected_publication_story(item)
        leader = str(item.get("leader") or item.get("watch_person") or "").strip()
        if protected and leader and leader not in people:
            people = list(people or []) + [leader]
        item["model_release_priority"] = bool(model_bonus)
        item["model_release_bonus_legacy"] = model_bonus
        item["priority_person_interview"] = bool(protected)
        item["priority_person_bonus_legacy"] = people_bonus if protected else 0.0
        item["priority_story_people"] = people
        item["_rank_is_tier0"] = protected
        item["final_editorial_score"] = canonical_rank_score(item)
    return items


def _score(item):
    return float(item.get("final_editorial_score", 0) or 0)


def _bounded_discovery_priority_boost(item):
    """Bounded ordering nudge for strategically important current events.

    This changes only the early ranking order used to populate the candidate window;
    it does not alter canonical editorial scores, bypass quality gates, grant Tier-0
    protection, or increase publication capacity.
    """
    if item.get("major_ai_product_release"):
        return 0.18
    if item.get("model_release_priority"):
        return 0.15
    if item.get("strategic_ai_leader_statement"):
        return 0.12
    return 0.0


def _source_key(item):
    return str(item.get("source") or item.get("source_name") or "unknown").strip().lower() or "unknown"


def _rotation_source_counts(history, rotation_days):
    cutoff = time.time() - max(0, int(rotation_days)) * 86400
    counts = {}
    for record in history or []:
        if str(record.get("content_type") or "").strip().lower() == "education":
            continue
        try:
            ts = float(record.get("ts", 0) or 0)
        except (TypeError, ValueError):
            continue
        if ts < cutoff:
            continue
        source = str(record.get("source") or "unknown").strip().lower() or "unknown"
        counts[source] = counts.get(source, 0) + 1
    return counts


def _window_counts(history, window_items):
    """Cross-run rotation counts over the last `window_items` published, non-education
    items (a proxy for "the last `window_runs` runs" — see mission_policy.yaml's
    rotation block, which sets window_runs/max_same_source_in_window/
    max_same_area_in_window). Unlike _rotation_source_counts (a calendar-day lookback
    used only as a soft ranking penalty), these counts feed a hard cap in
    unified_editorial_selection._Portfolio.admissible.
    """
    recent = [r for r in (history or []) if str(r.get("content_type") or "").strip().lower() != "education"]
    recent = recent[-max(0, int(window_items or 0)):] if window_items else []
    source_counts, area_counts = {}, {}
    for record in recent:
        source = str(record.get("source") or "unknown").strip().lower() or "unknown"
        source_counts[source] = source_counts.get(source, 0) + 1
        area = mission_area(record)
        area_counts[area] = area_counts.get(area, 0) + 1
        if _is_genetics_heavy(record):
            area_counts["__genetics__"] = area_counts.get("__genetics__", 0) + 1
        if _is_health_medical_heavy(record):
            area_counts["__health_medical__"] = area_counts.get("__health_medical__", 0) + 1
    return source_counts, area_counts


def _diversify_normal_candidates(normal, max_posts, max_per_source, max_per_type, policy):
    policy = policy or {}
    rotation_days = int(policy.get("rotation_days", 7) or 7)
    try:
        source_history = _pipeline.load_source_history()
    except Exception as exc:
        logger.warning("Source history unavailable: %s", exc, exc_info=True)
        source_history = []
    recent_source_counts = _rotation_source_counts(source_history, rotation_days)
    try:
        _, seen_signatures = load_seen()
        seen_signatures = [
            value
            for value in seen_signatures
            if isinstance(value, str) and value.startswith("__semantic_story__:")
        ]
    except Exception as exc:
        logger.warning("Semantic history unavailable: %s", exc, exc_info=True)
        seen_signatures = []
    contract = load_editorial_contract()
    requested = max(0, int(max_posts or 0))
    buffer = max(0, int(contract.get("replacement_buffer", 0) or 0))
    limit = min(len(normal), max(requested + buffer, int(contract["candidate_window"] or 0)))
    strict_relevance = bool(policy.get("strict_relevance", False))
    window_items = int(contract.get("window_runs", 6) or 6) * max(1, requested)
    window_source_counts, window_area_counts = _window_counts(source_history, window_items)
    history_topic_window = max(0, int(contract.get("history_topic_guard_window", 24) or 24))
    history_topic_threshold = float(contract.get("history_topic_guard_threshold", 0.66) or 0.66)
    history_topic_soft_threshold = float(contract.get("history_topic_guard_soft_threshold", 0.60) or 0.60)
    history_topic_anchor_min = max(1, int(contract.get("history_topic_guard_min_anchor_overlap", 1) or 1))
    normal, topic_repetition_blocked = filter_history_topic_repetition(
        normal,
        seen_signatures,
        window=history_topic_window,
        threshold=history_topic_threshold,
        soft_threshold=history_topic_soft_threshold,
        min_anchor_overlap=history_topic_anchor_min,
    )
    if topic_repetition_blocked:
        print(
            f"[Topic Repetition Guard] normal_candidates_blocked={topic_repetition_blocked} history_window={history_topic_window}",
            flush=True,
        )

    selected = select_regular_portfolio(
        normal,
        max_posts=limit,
        max_per_source=max_per_source,
        max_per_type=max_per_type,
        recent_source_counts=recent_source_counts,
        contract=contract,
        mission_aware=bool(policy.get("mission_aware", False)),
        strict_relevance=strict_relevance,
        window_source_counts=window_source_counts,
        window_area_counts=window_area_counts,
        history_signatures=seen_signatures[-120:],
    )
    source_counts = {}
    for item in selected:
        key = _source_key(item)
        source_counts[key] = source_counts.get(key, 0) + 1
    diversity_values = [float(x.get("portfolio_information_gain", 0.0) or 0.0) for x in selected]
    max_topic_repeat = max((float(x.get("topic_similarity_to_selected", 0.0) or 0.0) for x in selected), default=0.0)
    max_history_topic_repeat = max((float(x.get("history_topic_similarity", 0.0) or 0.0) for x in selected), default=0.0)
    max_entity_repeat = max((float(x.get("current_entity_overlap", 0.0) or 0.0) for x in selected), default=0.0)
    print(
        f"[Editorial Diversity Audit] selected={len(selected)} unique_sources={len(source_counts)} "
        f"areas={sorted({mission_area(x) for x in selected})} content_types={sorted({str(x.get('content_type') or 'unknown').lower() for x in selected})} "
        f"min_information_gain={min(diversity_values, default=0.0):.1f} max_current_topic_similarity={max_topic_repeat:.3f} "
        f"max_history_topic_similarity={max_history_topic_repeat:.3f} max_entity_overlap={max_entity_repeat:.3f} "
        f"history_signatures={len(seen_signatures[-120:])}",
        flush=True,
    )
    print(f"[Source Diversity Gate] rotation_days={rotation_days} candidates={len(normal)} selected={len(selected)} source_counts={source_counts} recent_source_counts={recent_source_counts} window_items={window_items} window_source_counts={window_source_counts} window_area_counts={window_area_counts} adaptive=true preferred_source_cap={contract['preferred_max_same_source']} hard_source_cap={contract['hard_max_same_source']} candidate_window={limit} replacement_buffer={buffer} mission_aware={bool(policy.get('mission_aware', False))} strict_relevance={strict_relevance}", flush=True)
    return selected


def _semantic_comparison_possible(candidate_title, candidate_summary, record):
    """Cheap necessary-condition filter before the expensive semantic guard.

    This function can only reject a comparison from further work; it never
    declares a duplicate. The full publication guard remains authoritative.
    """
    candidate_signature = get_story_signature({"title": candidate_title, "summary": candidate_summary})
    stored_signature = get_story_signature(record)
    shared_anchors = len(set(candidate_signature.get("anchors", [])) & set(stored_signature.get("anchors", [])))
    if shared_anchors >= 2:
        return True
    candidate_title_text = str(candidate_signature.get("title_text") or "")
    stored_title_text = str(stored_signature.get("title_text") or "")
    if not candidate_title_text or not stored_title_text:
        return False
    return difflib.SequenceMatcher(None, candidate_title_text, stored_title_text).ratio() >= 0.75


def _exclude_published_candidates(items):
    started = time.perf_counter()
    records = _load_records()
    index = cached_publication_index(
        records,
        cache_key=(str(LEDGER_PATH.resolve()),),
    )
    if not index.records or not items:
        return items

    kept, blocked = [], {"canonical_url": 0, "title": 0, "semantic": 0}
    semantic_bypassed = protected_same_story_blocked = 0
    semantic_prefiltered = semantic_comparisons = 0

    for item in items:
        candidate_url = _canonical_url(item.get("canonical_url") or item.get("link") or item.get("url") or "")
        title = _normalized_title(item.get("title") or "")
        summary = str(item.get("summary") or item.get("description") or "")
        protected = _is_protected_publication_story(item)
        conflict = conflict_record = None

        if candidate_url and index.has_url(candidate_url):
            conflict, conflict_record = "canonical_url", index.url_record(candidate_url)
        elif title and index.has_title(title):
            conflict, conflict_record = "title", index.title_record(title)

        if conflict is None:
            candidate_records = index.semantic_candidates(item, limit=10)
            if protected:
                for record in candidate_records:
                    if not str(record.get("title") or "").strip():
                        continue
                    event_kind, _event_score, _event_evidence = compare_events(item, record)
                    if event_kind == "UPDATE":
                        continue
                    semantic_comparisons += 1
                    index.note_comparison()
                    same_protected_story = probable_same_story(item, record)
                    if item.get("golden_priority") and not same_protected_story:
                        same_protected_story = (
                            _semantic_conflict(title, summary, record)
                            >= REGULAR_SAME_STORY_THRESHOLD
                        )
                    if same_protected_story:
                        conflict, conflict_record = "semantic", record
                        protected_same_story_blocked += 1
                        break
                if conflict is None:
                    semantic_bypassed += 1
            else:
                for record in candidate_records:
                    if not str(record.get("title") or "").strip():
                        continue
                    if not _semantic_comparison_possible(title, summary, record):
                        semantic_prefiltered += 1
                        continue
                    semantic_comparisons += 1
                    index.note_comparison()
                    if _semantic_conflict(title, summary, record) >= REGULAR_SAME_STORY_THRESHOLD:
                        conflict, conflict_record = "semantic", record
                        break

        if conflict:
            blocked[conflict] += 1
            if conflict == "semantic":
                print(
                    f"[Pre-Ranking Publication Guard] semantic block title={str(item.get('title',''))[:90]} "
                    f"matched={str((conflict_record or {}).get('title',''))[:90]}",
                    flush=True,
                )
            continue
        kept.append(item)

    total_blocked = sum(blocked.values())
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    print(
        f"[Pre-Ranking Publication Guard] excluded={total_blocked} "
        f"canonical={blocked['canonical_url']} title={blocked['title']} semantic={blocked['semantic']} "
        f"semantic_prefiltered={semantic_prefiltered} semantic_comparisons={semantic_comparisons} "
        f"protected_semantic_bypassed={semantic_bypassed} protected_same_story_blocked={protected_same_story_blocked} "
        f"ledger={len(index.records)} semantic_window={len(index.semantic_records)} "
        f"remaining={len(kept)} elapsed_ms={elapsed_ms:.1f}",
        flush=True,
    )
    return kept


def _priority_story_diversified(items):
    """Keep the newest substantive item for each watched person.

    Priority-person coverage is not a score competition between people. Once an
    item passes the substantive/technology relevance gates, recency is the primary
    ordering signal; quality/evidence only break freshness ties.
    """
    best_by_person = {}
    for item in items:
        people = list(item.get("priority_story_people") or [])
        if not people:
            leader = str(item.get("leader") or item.get("watch_person") or "").strip()
            people = [leader] if leader else [f"__item__{id(item)}"]
        freshness = freshness_score(item, 36.0)
        candidate_key = (
            freshness,
            str(item.get("published") or item.get("published_at") or ""),
            _score(item),
            float(item.get("signal_score", 0) or 0),
            int(item.get("leader_source_authority", 0) or 0),
        )
        for person in people:
            current = best_by_person.get(person)
            if current is None or candidate_key > current[0]:
                best_by_person[person] = (candidate_key, item)
    selected = {id(item): item for _, (_, item) in best_by_person.items()}
    return sorted(
        selected.values(),
        key=lambda x: (
            freshness_score(x, 36.0),
            str(x.get("published") or x.get("published_at") or ""),
            _score(x),
            float(x.get("signal_score", 0) or 0),
        ),
        reverse=True,
    )


def _global_ranked_selection(items, max_posts, max_per_source, max_per_type, policy):
    started = time.monotonic()
    eligible = [x for x in items if not x.get("duplicate") and not x.get("publication_blocked")]
    eligible = _exclude_published_candidates(eligible)
    _prepare_rank_features(eligible)

    # Activate mission-specialist roles before global portfolio arbitration.
    # These are candidate annotations only; they never create extra Telegram slots.
    special_pool = [
        x for x in eligible
        if not x.get("_rank_is_tier0")
        and not x.get("protected_slot")
        and not x.get("people_lane")
    ]
    used_special_ids: set[int] = set()
    mind_candidate = choose_additive_candidate(
        special_pool,
        existing_ids=used_special_ids,
        max_rank=12,
    )
    if mind_candidate is not None:
        used_special_ids.add(id(mind_candidate))
        mind_candidate["_portfolio_selection_score"] = float(mind_candidate.get("mind_editorial_score", 0) or 0)
        mind_candidate["final_editorial_score"] = mind_candidate["_portfolio_selection_score"]
    technical_candidates = choose_technical_trend_candidate(
        special_pool,
        existing_ids=used_special_ids,
        max_items=1,
    )
    for candidate in technical_candidates:
        used_special_ids.add(id(candidate))
        candidate["_portfolio_selection_score"] = float(candidate.get("technical_trend_score", 0) or 0)
        candidate["final_editorial_score"] = candidate["_portfolio_selection_score"]
    voice_candidates = choose_voices_candidate(
        special_pool,
        existing_ids=used_special_ids,
        max_items=2,
    )
    for candidate in voice_candidates:
        used_special_ids.add(id(candidate))
        candidate["_portfolio_selection_score"] = float(candidate.get("voices_perspectives_score", 0) or 0)
        candidate["final_editorial_score"] = candidate["_portfolio_selection_score"]
    print(
        f"[Special Lane Annotation] mind={1 if mind_candidate else 0} "
        f"technical={len(technical_candidates)} voices={len(voice_candidates)} "
        "roles_are_candidate_annotations=true",
        flush=True,
    )

    print(f"[Ranking Timing] feature_cache items={len(eligible)} elapsed={time.monotonic()-started:.3f}s", flush=True)
    # Freshness is the primary ordering signal for normal stories. Quality,
    # signal and authority remain tie-breakers so an older high-score item cannot
    # routinely displace a materially newer relevant item. Protected/Tier-0
    # handling remains unchanged below this ordering layer.
    eligible.sort(key=lambda x: (
        int(bool(x.get("_rank_is_tier0"))),
        freshness_score(x, 36.0) + _bounded_discovery_priority_boost(x),
        # Freshness remains the next tie-breaker; priority nudges do not erase recency.
        freshness_score(x, 36.0),
        str(x.get("published", "")),
        _score(x),
        int(bool(x.get("model_release_priority"))),
        float(x.get("signal_score", 0) or 0),
        int(x.get("leader_source_authority", 0) or 0),
    ), reverse=True)
    priority_candidates = [x for x in eligible if x.get("_rank_is_tier0")]
    normal = [x for x in eligible if not x.get("_rank_is_tier0")]
    # Golden Priority must retain every independent qualifying event from a
    # watched person; the ordinary Tier-0 lane keeps its legacy one-per-person
    # diversity rule. Event-level deduplication has already run upstream.
    golden_priority_candidates = [x for x in priority_candidates if x.get("golden_priority")]
    ordinary_priority_candidates = [x for x in priority_candidates if not x.get("golden_priority")]
    golden_priority_candidates.sort(
        key=lambda x: (
            freshness_score(x, 36.0),
            str(x.get("published") or x.get("published_at") or ""),
        ),
        reverse=True,
    )
    priority = golden_priority_candidates + _priority_story_diversified(ordinary_priority_candidates)
    priority_ids = {id(x) for x in priority}
    normal = [x for x in normal if id(x) not in priority_ids]
    contract = load_editorial_contract()
    candidate_window = max(4, min(len(normal), int(contract["candidate_window"] or 6) + int(contract.get("replacement_buffer", 0) or 0)))
    normal_window = _diversify_normal_candidates(normal, candidate_window, max_per_source, max_per_type, policy)
    # TypeSafe only reranks the canonical candidate window; replacement-buffer
    # candidates remain untouched so the existing fallback contract is preserved.
    typesafe_window_size = min(len(normal_window), int(contract["candidate_window"] or 6))
    typesafe_head = rerank_candidates(normal_window[:typesafe_window_size])
    normal_window = typesafe_head + normal_window[typesafe_window_size:]
    ranked = priority + normal_window
    normal_rank = tier0_rank = 0
    for global_rank, item in enumerate(ranked, 1):
        is_tier0 = bool(item.get("_rank_is_tier0"))
        item["period_rank"] = global_rank
        item["publication_rank_assigned"] = True
        is_special = bool(
            item.get("mind_lane_selected")
            or item.get("technical_trend_lane_selected")
            or item.get("voices_perspectives_lane_selected")
        )
        if is_tier0:
            tier0_rank += 1
            item["tier0_rank"] = tier0_rank
            item["normal_period_rank"] = None
        elif is_special:
            item["normal_period_rank"] = None
            item["tier0_rank"] = None
        else:
            normal_rank += 1
            item["normal_period_rank"] = normal_rank
            item["tier0_rank"] = None
    print("[Global Final Ranking] " + ", ".join(f"rank={x['period_rank']} normal_rank={x.get('normal_period_rank')} tier0_rank={x.get('tier0_rank')} score={x['final_editorial_score']} priority_person={x.get('priority_person_interview',False)} model_release={x.get('model_release_priority',False)} title={str(x.get('title',''))[:90]}" for x in ranked), flush=True)
    print(f"[Tier0 Interview Priority] retained={len(priority)} quota_exempt=true unique_people=true", flush=True)
    print(f"[Normal Ranking Window] retained={len(normal_window)} normal_candidate_window={candidate_window} replacement_buffer={contract.get('replacement_buffer',0)} publication_capacity={contract['max_posts']}", flush=True)
    print(f"[Ranking Timing] total elapsed={time.monotonic()-started:.3f}s", flush=True)
    return ranked


def _substantive_protected_activity(item):
    """Allow Tier-0 activity only for a concrete leader event with AI/tech evidence."""
    text = " ".join(str(item.get(k) or "") for k in ("title", "summary", "description")).casefold()
    activity = any(term in text for term in _PROTECTED_ACTIVITY_TERMS)
    tech = any(term in f" {text} " for term in _PROTECTED_TECH_TERMS)
    return activity and tech


def _eligibility_split(items, max_protected=2):
    candidates, regular = [], []
    for raw in items:
        item = dict(raw)
        is_golden = bool(item.get("golden_priority"))
        is_interview = _pipeline._is_protected_leader_interview(item)
        is_activity = not is_interview and _pipeline._is_protected_leader_activity(item)
        if is_golden or is_interview or is_activity:
            authority = _pipeline._leader_source_authority(item)
            if is_golden and authority < 2:
                print(f"[Golden Priority Source Gate] rejected non-authoritative source: {str(item.get('source') or '')[:100]}", flush=True)
                continue
            if ((is_activity and not _substantive_protected_activity(item) and not is_golden)
                    or not _technology_relevant(item)):
                item["protected_content"] = False
                item["leader_watch_protected"] = False
                item["protected_slot"] = False
                item["_rank_is_tier0"] = False
                item["protected_reason"] = "leader_protection_not_substantive_technology_relevant"
                regular.append(item)
                print(f"[Leader Protection Gate] demoted weak activity: {str(item.get('title', ''))[:120]}", flush=True)
                continue
            item["protected_content"] = True
            item["protected_reason"] = "golden_priority_global_thought_leader" if is_golden else ("leader_interview" if is_interview else "leader_activity")
            item["_ai_link"] = True
            item["leader_watch_protected"] = True
            item["leader_source_authority"] = _pipeline._leader_source_authority(item)
            item["_rank_is_tier0"] = True
            leader = str(item.get("leader") or item.get("watch_person") or "").strip()
            if leader:
                item["priority_story_people"] = [leader]
            candidates.append(item)
        else:
            regular.append(item)
    # Freshness is primary. Golden candidates are never capped by the normal
    # protected reservation; the legacy cap continues to apply to other leaders.
    candidates.sort(
        key=lambda x: (
            1 if x.get("golden_priority") else 0,
            freshness_score(x, 36.0),
            str(x.get("published") or x.get("published_at") or ""),
            1 if _pipeline._direct_interview_signal(x) else 0,
            int(x.get("leader_source_authority", 0) or 0),
            float(x.get("editorial_score", 0) or 0),
        ),
        reverse=True,
    )
    golden = [x for x in candidates if x.get("golden_priority")]
    ordinary = [x for x in candidates if not x.get("golden_priority")]
    limit = max(0, int(max_protected))
    selected = golden + ordinary[:limit]
    for item in selected:
        item["protected_slot"] = True
        item["protected_content"] = True
        item["leader_watch_protected"] = True
        item["_rank_is_tier0"] = True
    for item in ordinary[limit:]:
        item["protected_slot"] = False
        item["protected_content"] = False
        item["leader_watch_protected"] = False
        item["_rank_is_tier0"] = False
        item["priority_person_interview"] = False
    regular.extend(ordinary[limit:])
    print(f"[Protected Leader Eligibility] candidates={len(candidates)} golden={len(golden)} ordinary_slots={min(len(ordinary), limit)} golden_cap_exempt=true", flush=True)
    return selected, regular


def main(hooks=None):
    configure_logging()
    merged = dict(hooks or {})
    merged.setdefault("select_editorial", _global_ranked_selection)
    merged.setdefault("split_protected", _eligibility_split)
    return _pipeline.main(hooks=merged)

select_editorial = _global_ranked_selection

for _name in ("load_yaml", "LEADER_CONFIG_PATH", "_direct_interview_signal", "summarize_item", "format_post", "mark_as_seen", "send_to_telegram_safe", "resolve_source_image", "_source_tier", "_persist_item_success"):
    if hasattr(_pipeline, _name):
        globals()[_name] = getattr(_pipeline, _name)
