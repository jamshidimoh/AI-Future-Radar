"""Independent Mind/Ideas/Voices editorial lane.

This lane has its own relevance score and selection policy. It is deliberately
independent from the normal-news ranking floor: NORMAL_SCORE_FLOOR is never used
for eligibility or selection here. Shared publication-history, source-safety and
final editorial quality contracts remain enforced downstream.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

from src.future_significance import build_future_features
from src.source_authority import resolve_source_tier

ROOT = Path(__file__).resolve().parents[1]
PEOPLE_PATH = ROOT / "config" / "pioneers.yaml"
SPECIAL_MAX_PER_PERIOD = 2
SPECIAL_RANK_WINDOW = 12
MIND_IDEAS_VOICES_SCORE_FLOOR = 50.0

INTERVIEW_TYPES = {
    "interview", "podcast", "talk", "lecture", "fireside", "conversation", "discussion", "q&a",
}
INTERVIEW_SIGNAL_TERMS = (r"\binterview\b", r"\bpodcast\b", r"\bconversation\b", r"\bfireside\b", r"\bq&a\b", r"\bdiscussion\b", r"\bguest\b", r"\bepisode\b")
MISSION_AREAS = {"mind", "mind_cognition", "future", "future_governance", "convergence", "ai", "ai_core"}
SPECIAL_SIGNAL_PATTERNS = (
    r"\bconsciousness\b", r"\bartificial consciousness\b", r"\bmachine consciousness\b",
    r"\bself-awareness\b", r"\bsentience\b", r"\bqualia\b", r"\bcognitive science\b",
    r"\bphilosophy of mind\b", r"\bphilosophy of science\b", r"\bphilosophy of technology\b",
    r"\bphilosophy of ai\b", r"\bepistemology of ai\b", r"\bawareness\b", r"\bcognition\b",
    r"\bhard problem of consciousness\b", r"\bmind[- ]body problem\b",
    r"\bsubjective experience\b", r"\bphenomenal consciousness\b",
    r"\btechnological singularity\b", r"\bsingularity\b", r"\bsuperintelligence\b",
    r"\bintelligence explosion\b", r"\brecursive self-improvement\b",
    r"\bhuman[- ]ai coevolution\b", r"\bfuture of intelligence\b", r"\bfuture of mind\b",
    r"\bposthuman(?:ism)?\b", r"\btranshumanism\b", r"\bmachine agency\b",
    r"\bintelligence beyond human\b",
    r"\bphilosophy of consciousness\b", r"\bfunctionalism\b", r"\bcomputationalism\b",
    r"\bembodied cognition\b", r"\bextended mind\b", r"\bglobal neuronal workspace\b",
    r"\bglobal workspace theory\b", r"\bintegrated information theory\b",
    r"\bmental causation\b", r"\bfree will\b", r"\bintentionality\b",
    r"\bepistemology of science\b", r"\bepistemic agency\b", r"\bscientific realism\b",
    r"\bphilosophy of scientific explanation\b", r"\bphilosophy of scientific discovery\b",
    r"\bphilosophy of scientific method\b", r"\bfalsifiability\b",
    r"\bneuroscience\b", r"\bneurotechnology\b", r"\bbrain-computer interface\b", r"\bbrain-computer\b",
    r"\bfuturology\b", r"\bfutures? research\b", r"\bforesight\b", r"\bfuture studies\b",
    r"\bsociology\b", r"\bsocial science\b", r"\banthropology\b", r"\bsociety and technology\b", r"\btechnology and society\b",
    r"\bai\s+and\s+(?:the\s+)?mind\b",
    r"آگاهی", r"خودآگاهی", r"هوشیاری", r"شناخت", r"علوم شناختی",
    r"فلسفه(?:ٔ|‌)? ذهن", r"فلسفه(?:ٔ|‌)? علم", r"فلسفه(?:ٔ|‌)? فناوری",
    r"مغز", r"رابط مغز و رایانه", r"هوش مصنوعی و ذهن",
    r"مسئله دشوار آگاهی", r"مسئله ذهن و بدن",
    r"تجربه ذهنی", r"تجربه پدیداری", r"آگاهی پدیداری",
    r"تکینگی فناورانه", r"سینگولاریتی", r"ابرهوش", r"انفجار هوش",
    r"خودبهبودی بازگشتی", r"هم‌تکاملی انسان و هوش مصنوعی",
    r"آینده هوش", r"آینده ذهن", r"فراانسان‌گرایی", r"پساانسان‌گرایی", r"کارکردگرایی", r"محاسبات‌گرایی",
    r"شناخت بدن‌مند", r"ذهن گسترش‌یافته", r"فضای کار جهانی", r"نظریه فضای کار جهانی",
    r"نظریه اطلاعات یکپارچه", r"علیت ذهنی", r"اراده آزاد", r"قصدیت", r"معرفت‌شناسی علم",
    r"عاملیت معرفتی", r"واقع‌گرایی علمی", r"فلسفه تبیین علمی", r"فلسفه کشف علمی",
    r"فلسفه روش علمی", r"ابطال‌پذیری",
)
PERSON_KEYS = (
    "watch_person", "person", "person_name", "leader", "leader_name", "expert", "expert_name",
    "author", "speaker", "guest", "interviewee", "researcher",
)


def _text(item: dict[str, Any]) -> str:
    fields = ("title", "summary", "description", "mission_area", "category", "content_type", "tags", "keywords", *PERSON_KEYS)
    return " ".join(str(item.get(key) or "") for key in fields).casefold()


def _registry_names() -> set[str]:
    try:
        document = yaml.safe_load(PEOPLE_PATH.read_text(encoding="utf-8")) or {}
        return {
            str(person.get("name")).strip().casefold()
            for person in document.get("people", []) or []
            if isinstance(person, dict) and str(person.get("name") or "").strip()
        }
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return set()


def _named_registry_person(item: dict[str, Any]) -> bool:
    names = _registry_names()
    if not names:
        return False
    text = _text(item)
    values = [str(item.get(key) or "").strip().casefold() for key in PERSON_KEYS]
    return any(name in text or name == value for name in names for value in values)


def _explicit_person_signal(item: dict[str, Any]) -> bool:
    classification = item.get("leader_signal_classification") or {}
    if isinstance(classification, dict) and classification.get("accepted"):
        return True
    for key in ("is_leader_watch", "expert_signal", "expert_source_signal", "priority_person_signal"):
        if item.get(key):
            return True
    try:
        return int(item.get("leader_priority", 0) or 0) >= 8
    except (TypeError, ValueError):
        return False


def _trusted_source(item: dict[str, Any]) -> bool:
    """Judge the editorial publisher, not the discovery transport.

    Google News may carry a verified publisher identity and domain. Trust that
    publisher, not the aggregator transport. Unknown aggregator payloads and
    community/forum sources remain excluded.
    """
    actual_source_text = " ".join(
        str(item.get(key) or "")
        for key in ("source_name", "source_domain", "publisher", "source")
    ).casefold()
    if any(marker in actual_source_text for marker in ("reddit", "community", "aggregator")):
        return False

    transport_text = str(item.get("source_type") or "").strip().casefold()
    is_aggregator_transport = any(
        marker in transport_text for marker in ("aggregator", "google_news", "news_aggregator")
    )
    if not is_aggregator_transport:
        return True

    publisher_name = str(item.get("source_name") or item.get("publisher") or item.get("source") or "").strip()
    publisher_url = item.get("source_domain") or item.get("source_href") or item.get("publisher_url") or ""
    try:
        supplied_tier = int(item.get("source_tier", item.get("tier", 3)) or 3)
    except (TypeError, ValueError):
        supplied_tier = 3
    resolved_tier = resolve_source_tier(
        source_name=publisher_name, source_url=publisher_url, configured_tier=supplied_tier
    )
    return resolved_tier <= 2


def _mission(item: dict[str, Any]) -> str:
    return str(item.get("mission_area") or item.get("category") or "").strip().casefold()


def _thematic_signal(item: dict[str, Any]) -> bool:
    return any(re.search(pattern, _text(item)) for pattern in SPECIAL_SIGNAL_PATTERNS)


def _genetics_primary_without_mind_bridge(item: dict[str, Any]) -> bool:
    """Keep broad genomics/biotech stories out of the Mind lane unless genuinely bridged."""
    content = " ".join(str(item.get(key) or "") for key in ("title", "summary", "description")).casefold()
    genetics = re.search(
        r"\b(?:genetic|genetics|genomic|genomics|genome|crispr|gene editing|gene expression|synthetic biology|protein engineering)\b",
        content,
    )
    if not genetics:
        return False
    bridge = re.search(
        r"\b(?:consciousness|self-awareness|sentience|cognition|cognitive science|neuroscience|brain-computer|"
        r"philosophy of mind|philosophy of science|philosophy of ai|machine awareness|future of ai|future of intelligence|"
        r"human-ai convergence|futures research|foresight|organoid intelligence)\b",
        content,
    )
    return not bool(bridge)


def _ai_relevant(item: dict[str, Any]) -> bool:
    text = _text(item)
    mission = _mission(item)
    # A Mind lane label is not topical evidence. Require an actual thematic
    # signal in the story content before allowing an explicit Mind classification.
    if mission in {"mind", "mind_cognition"} and _thematic_signal(item):
        return True
    ai_terms = (
        "artificial intelligence", "machine learning", "llm", "foundation model",
        "agentic", "reasoning", "frontier model", "ai safety", "ai governance",
        "superintelligence", "technological singularity", "intelligence explosion",
        "recursive self-improvement", "human-ai coevolution", "artificial general intelligence",
        "robotics", "physical ai", "computer use", "neurotechnology", "bci",
        "genomics", "synthetic biology", "quantum computing", "هوش مصنوعی",
        "یادگیری ماشین", "مدل بنیادی", "عامل هوشمند", "ربات",
    )
    if any(term in text for term in ai_terms):
        return True
    return bool(re.search(r"\bai\b", text))


def _importance_evidence(item: dict[str, Any]) -> bool:
    """Require substantive importance, not merely topical or interview metadata."""
    classification = str(item.get("editorial_class") or "").strip().casefold()
    if classification in {"research_breakthrough", "leader_interview", "convergence_signal", "major_industry_news"}:
        return True

    source_tier = 3
    try:
        source_tier = int(item.get("source_tier", 3) or 3)
    except (TypeError, ValueError):
        source_tier = 3

    ctype = str(item.get("content_type") or "").strip().casefold()
    expert_deep = bool(item.get("expert_deep_lane"))
    research_signal = bool(item.get("research_signal"))
    interview_signal = bool(item.get("interview_signal")) or _interview_signal(item)

    # A strong domain-specific signal is sufficient for this protected lane;
    # final publication importance remains enforced downstream. Generic
    # interviews without a domain signal still fail the earlier AI-relevance gate.
    if _thematic_signal(item):
        return True

    # A verified expert interview/research item from a high-authority source is
    # intrinsically meaningful enough for this lane; generic interviews are not.
    if source_tier <= 2 and (
        (expert_deep and interview_signal)
        or (research_signal and ctype in {"research", "paper", "study", "experiment"})
    ):
        return True

    features = build_future_features(item)
    strong_dimensions = (
        "capability_shift", "breakthrough", "cross_domain_impact",
        "strategic_implication", "research_depth", "human_societal_impact",
        "future_horizon", "insight_density",
    )
    qualifying = sum(1 for key in strong_dimensions if float(features.get(key, 0.0) or 0.0) >= 0.34)
    return qualifying >= 2


def _interview_signal(item: dict[str, Any]) -> bool:
    content_type = str(item.get("content_type") or "").strip().casefold()
    source_type = str(item.get("source_type") or item.get("type") or item.get("format") or "").strip().casefold()
    text = _text(item)
    return content_type in INTERVIEW_TYPES or source_type in INTERVIEW_TYPES or any(re.search(pattern, text) for pattern in INTERVIEW_SIGNAL_TERMS)


def is_mind_ideas_voices_candidate(item: dict[str, Any]) -> bool:
    """Eligibility gate only; deliberately does not reference a normal score floor."""
    if str(item.get("content_type") or "").strip().casefold() == "education":
        return False
    if not _trusted_source(item):
        return False
    if item.get("protected_slot") or item.get("_rank_is_tier0"):
        return False
    if _genetics_primary_without_mind_bridge(item):
        return False
    mission = _mission(item)
    thematic = _thematic_signal(item)
    registry_person = _named_registry_person(item)
    explicit_person = _explicit_person_signal(item)
    interview = _interview_signal(item)
    if not _ai_relevant(item):
        return False
    if thematic:
        return True
    # Eligibility identifies valid candidates for this lane. Final publication
    # importance is enforced later by the production publication gate, so valid
    # AI interviews/podcasts and strong thematic signals must remain discoverable.
    # The Mind lane is first-class only for actual mind/awareness content or
    # an identifiable expert voice. Generic forum/programming videos must not
    # consume its single publication slot merely because they are labelled
    # interviews or podcasts.
    person_identity = registry_person or any(
        str(item.get(key) or "").strip()
        for key in ("watch_person", "person", "person_name", "leader", "leader_name", "expert", "expert_name", "author", "speaker", "guest", "interviewee", "researcher")
    )
    if mission in {"mind_cognition", "mind"}:
        # A notable expert, high-tier source, or research label cannot turn
        # unrelated astronomy/physics into a cognition story. Those signals may
        # rank a relevant article, but the article must first contain a real
        # consciousness, cognition, neuroscience, philosophy-of-mind, or related
        # thematic anchor.
        return False
    # Generic expert interviews belong to the dedicated Voices lane.
    # The Mind lane accepts an interview only when its content is substantively
    # tied to mind/cognition/future questions or an explicit thematic signal.
    if interview and (
        thematic
        or (mission in {"mind", "mind_cognition", "future", "future_governance"} and (registry_person or person_identity))
    ):
        return True
    if not _importance_evidence(item):
        return False
    if item.get("research_signal") and str(item.get("content_type") or "").strip().casefold() in {
        "research", "paper", "study", "experiment"
    }:
        return True
    if str(item.get("editorial_class") or "").strip().casefold() in {
        "research_breakthrough", "convergence_signal", "leader_interview", "major_industry_news"
    }:
        return True
    return mission in {"future", "future_governance", "convergence", "ai", "ai_core", "mind"} and (
        registry_person or explicit_person
    )


def mind_ideas_voices_score(item: dict[str, Any]) -> float:
    """Independent 0-100 relevance/value score for the second publication domain."""
    score = 0.0
    mission = _mission(item)
    content_type = str(item.get("content_type") or "").strip().casefold()
    thematic = _thematic_signal(item)
    registry_person = _named_registry_person(item)
    explicit_person = _explicit_person_signal(item)
    if mission == "mind_cognition":
        score += 42.0
    elif mission == "mind":
        score += 38.0
    elif mission in {"future", "future_governance", "convergence"}:
        score += 28.0
    elif mission in {"ai", "ai_core"}:
        score += 18.0
    if thematic:
        score += 24.0
    if registry_person:
        score += 18.0
    elif explicit_person:
        score += 14.0
    if content_type in INTERVIEW_TYPES and (
        thematic or mission in {"mind", "mind_cognition", "future", "future_governance"}
    ):
        score += 10.0
    try:
        source_tier = int(item.get("source_tier", 3) or 3)
    except (TypeError, ValueError):
        source_tier = 3
    score += {1: 8.0, 2: 5.0, 3: 1.0}.get(source_tier, 0.0)
    if str(item.get("source_type") or "").casefold() in {"official", "university", "scientific", "specialist"}:
        score += 4.0
    return round(min(100.0, score), 2)


def _published_timestamp(item: dict[str, Any]) -> float:
    raw = str(item.get("published") or item.get("published_at") or item.get("date") or "").strip()
    if not raw:
        return 0.0
    try:
        from datetime import datetime, timezone
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (TypeError, ValueError):
        return 0.0


def choose_additive_candidates(
    candidates: Iterable[dict[str, Any]],
    *,
    existing_ids: set[int],
    max_rank: int = SPECIAL_RANK_WINDOW,
    max_items: int | None = SPECIAL_MAX_PER_PERIOD,
) -> list[dict[str, Any]]:
    """Select second-lane candidates using only the independent lane score.

    ``max_rank`` applies to the lane's own ranking, not ``normal_period_rank``.
    No NORMAL_SCORE_FLOOR or other normal-news score threshold is applied.
    """
    eligible: list[dict[str, Any]] = []
    for item in candidates:
        if id(item) in existing_ids or not is_mind_ideas_voices_candidate(item):
            continue
        item["mind_editorial_score"] = mind_ideas_voices_score(item)
        if float(item["mind_editorial_score"]) < MIND_IDEAS_VOICES_SCORE_FLOOR:
            continue
        eligible.append(item)
    eligible.sort(
        key=lambda item: (
            -float(item.get("mind_editorial_score", 0.0) or 0.0),
            -_published_timestamp(item),
        )
    )
    selected = (
        eligible[:max(0, max_rank)]
        if max_items is None
        else eligible[:max(0, max_items)]
    )
    for index, item in enumerate(selected, start=1):
        item["mind_period_rank"] = index
        item["period_rank"] = 1000 + index
        item["normal_period_rank"] = None
        item["protected_editorial_lane"] = "mind_ideas_voices"
        item["mind_lane_selected"] = True
        item["protected_content"] = True
        item["protected_lane_reason"] = "independent_mind_ideas_voices_score"
    return selected


def choose_additive_candidate(
    candidates: Iterable[dict[str, Any]],
    *,
    existing_ids: set[int],
    max_rank: int = SPECIAL_RANK_WINDOW,
) -> dict[str, Any] | None:
    return next(iter(choose_additive_candidates(candidates, existing_ids=existing_ids, max_rank=max_rank, max_items=1)), None)
