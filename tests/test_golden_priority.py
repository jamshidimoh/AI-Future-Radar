from pathlib import Path

import yaml

import period_ranked_pipeline as ranking
import production_entrypoint as production
from src.golden_priority import apply_golden_priority, load_golden_priority_policy

ROOT = Path(__file__).resolve().parents[1]


def test_golden_policy_is_exactly_twenty_and_starts_on_requested_date():
    policy = load_golden_priority_policy(ROOT / "config" / "golden_priority.yaml")
    assert len(policy["people"]) == 20
    assert policy["effective_from"] == "2026-12-10"
    assert policy["score_independent"] is True
    assert policy["quota_exempt"] is True
    assert policy["per_run_limit"] is None


def test_golden_priority_tags_only_dated_voice_signals_on_or_after_cutoff():
    policy = load_golden_priority_policy(ROOT / "config" / "golden_priority.yaml")
    items = [
        {
            "title": "Sam Altman on the future of AI",
            "content_type": "podcast",
            "published": "2026-12-10T08:00:00Z",
            "summary": "A substantive discussion of artificial intelligence.",
        },
        {
            "title": "Dario Amodei interview about frontier models",
            "content_type": "interview",
            "published": "2026-12-09T23:59:59Z",
        },
        {
            "title": "Demis Hassabis podcast about AI",
            "content_type": "podcast",
            "summary": "No publication timestamp is supplied.",
        },
        {
            "title": "A general AI research update",
            "content_type": "news",
            "published": "2026-12-10T08:00:00Z",
        },
    ]
    result = apply_golden_priority(items, policy)
    assert len(result) == 2
    assert result[0]["golden_priority"] is True
    assert result[0]["leader"] == "Sam Altman"
    assert result[0]["priority_tier"] == 0
    assert "golden_priority" not in result[1]


def test_golden_priority_resolves_canonical_aliases():
    policy = load_golden_priority_policy(ROOT / "config" / "golden_priority.yaml")
    result = apply_golden_priority(
        [{
            "title": "Yuval Harari discusses AI and the future",
            "content_type": "interview",
            "published": "2026-12-10",
        }],
        policy,
    )
    assert result[0]["golden_priority"] is True
    assert result[0]["leader"] == "Yuval Noah Harari"


def test_golden_priority_is_not_limited_by_ordinary_protected_slots(monkeypatch):
    monkeypatch.setattr(ranking._pipeline, "_is_protected_leader_interview", lambda item: bool(item.get("ordinary_interview")))
    monkeypatch.setattr(ranking._pipeline, "_is_protected_leader_activity", lambda item: False)
    monkeypatch.setattr(ranking._pipeline, "_leader_source_authority", lambda item: 3)
    monkeypatch.setattr(ranking, "_technology_relevant", lambda item: True)
    items = [
        {"title": f"Golden interview {i}", "golden_priority": True, "leader": "Sam Altman",
         "published": f"2026-12-10T0{i}:00:00Z", "content_type": "interview"}
        for i in range(4)
    ] + [
        {"title": "Ordinary leader interview", "ordinary_interview": True, "leader": "Andrew Ng",
         "published": "2026-12-10T10:00:00Z", "content_type": "interview"},
    ]
    selected, regular = ranking._eligibility_split(items, max_protected=1)
    assert sum(bool(item.get("golden_priority")) for item in selected) == 4
    assert len(selected) == 5
    assert regular == []


def test_golden_priority_is_not_cut_by_runtime_candidate_bound():
    candidates = [
        {"title": f"Golden candidate {i}", "golden_priority": True, "protected_slot": True,
         "protected_content": True, "_rank_is_tier0": True, "final_editorial_score": 1}
        for i in range(5)
    ]
    bounded = production._bound_runtime_candidates(
        candidates,
        max_posts=1,
        policy={"leader_protected_max": 1, "replacement_buffer": 0},
    )
    assert len(bounded) == 5
    assert all(item.get("golden_priority") for item in bounded)


def test_golden_priority_does_not_consume_normal_global_news_capacity():
    state = {"news_delivered_count": 11, "golden_priority_delivered_count": 7}
    assert not production._global_news_capacity_reached(state, {"golden_priority": True}, capacity=4)
    assert not production._global_news_capacity_reached(state, {"title": "normal story"}, capacity=5)
    assert production._global_news_capacity_reached(state, {"title": "normal story"}, capacity=4)
