from pathlib import Path

import yaml

from src.fetch_google_news import _load_watchlist_people_queries
from src.golden_coverage import build_golden_coverage_report, write_golden_coverage_report
from src.golden_priority import apply_golden_priority, load_golden_priority_policy
from src.story_gate import _technology_relevant
from src.summarize import _CONTENT_DEPTH, _DEFAULT_CONTENT_DEPTH, _summary_depth

ROOT = Path(__file__).resolve().parents[1]


def test_golden_policy_contains_approximately_twenty_one_and_starts_on_requested_date():
    policy = load_golden_priority_policy(ROOT / "config" / "golden_priority.yaml")
    assert len(policy["people"]) == 21
    assert policy["effective_from"] == "2026-12-10"
    assert policy["score_independent"] is True
    assert policy["quota_exempt"] is True
    assert policy["per_run_limit"] == 2


def test_golden_run_selection_is_bounded_and_prefers_newest_candidates():
    import production_entrypoint as production

    candidates = [
        {"golden_priority": True, "title": f"candidate-{i}", "published": f"2026-12-1{i}T00:00:00Z"}
        for i in range(1, 5)
    ]
    selected = production._golden_priority_candidates_for_run(candidates, limit=2)
    assert len(selected) == 2
    assert [item["title"] for item in selected] == ["candidate-4", "candidate-3"]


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
    assert len(result) == 4
    assert result[0]["golden_priority"] is True
    assert result[0]["leader"] == "Sam Altman"
    assert result[0]["priority_tier"] == 0
    assert all("golden_priority" not in item for item in result[1:])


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



def test_all_golden_people_have_date_bounded_voice_and_statement_discovery():
    policy = load_golden_priority_policy(ROOT / "config" / "golden_priority.yaml")
    watchlist = yaml.safe_load((ROOT / "config" / "leader_watchlist.yaml").read_text(encoding="utf-8"))
    watched = {
        str(name).casefold()
        for group in watchlist["people"].values()
        for name in group.get("names", [])
    }
    assert all(name.casefold() in watched for name in policy["people"])

    queries = _load_watchlist_people_queries()
    for name in policy["people"]:
        rows = [q for q in queries if str(q.get("watch_person") or "").casefold() == name.casefold()]
        assert {q.get("leader_format") for q in rows} >= {"voice", "social_post", "activity"}
        assert all("after:2026-12-09" in q["query"] for q in rows)





def test_golden_public_statements_use_specialized_persian_editorial_guidance():
    required_terms = {
        "social_post": "نویسنده",
        "reported_statement": "گزارش رسانه‌ای",
        "direct_statement": "گوینده",
        "tweet": "گوینده",
        "thread": "گوینده",
        "quote": "قابل انتساب",
        "opinion": "صاحب‌نظر",
        "leader_signal": "گوینده",
    }
    for content_type, term in required_terms.items():
        assert content_type in _CONTENT_DEPTH
        assert term in _CONTENT_DEPTH[content_type]
    golden_depth = _summary_depth({"content_type": "social_post", "golden_priority": True})
    ordinary_depth = _summary_depth({"content_type": "social_post"})
    assert _CONTENT_DEPTH["social_post"] in golden_depth
    assert _DEFAULT_CONTENT_DEPTH in ordinary_depth

def test_golden_priority_blocks_cross_publisher_rewrites_of_published_events(monkeypatch):
    import period_ranked_pipeline as ranking

    record = {
        "title": "Dario Amodei discusses AI safety and model development",
        "link": "https://example.com/old-interview",
    }
    candidate = {
        "title": "Dario Amodei discusses AI safety and model development",
        "link": "https://example.com/new-interview",
        "content_type": "interview",
        "summary": "A substantive interview about AI safety, frontier models and deployment risks.",
        "leader": "Dario Amodei",
        "golden_priority": True,
        "protected_slot": True,
    }
    monkeypatch.setattr(ranking, "_load_records", lambda: [record])
    assert ranking._exclude_published_candidates([candidate]) == []

def test_golden_priority_preserves_mind_and_consciousness_topics_without_ai_keyword():
    story = {
        "golden_priority": True,
        "content_type": "interview",
        "category": "mind",
        "title": "David Chalmers on the hard problem of consciousness",
        "summary": "A philosophical discussion of consciousness, qualia and the philosophy of mind.",
    }
    assert _technology_relevant(story) is True

def test_golden_priority_bypasses_tier0_score_and_topic_diversity_caps():
    import production_entrypoint as production

    story = {"golden_priority": True, "final_editorial_score": 0.0}
    assert production._is_tier0_publication_candidate(story) is True
    assert production._portfolio_diversity_block_reason(
        {"genetics_delivered_count": 100, "medical_health_delivered_count": 100},
        story,
        max_genetics=0,
        max_medical=0,
    ) is None

def test_golden_priority_is_not_limited_by_ordinary_protected_slots(monkeypatch):
    import period_ranked_pipeline as ranking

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
    import production_entrypoint as production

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
    import production_entrypoint as production

    state = {"news_delivered_count": 11, "golden_priority_delivered_count": 7}
    assert not production._global_news_capacity_reached(state, {"golden_priority": True}, capacity=4)
    assert not production._global_news_capacity_reached(state, {"title": "normal story"}, capacity=5)
    assert production._global_news_capacity_reached(state, {"title": "normal story"}, capacity=4)

def test_golden_queries_cover_public_statement_formats_and_mind_science_topics():
    policy = load_golden_priority_policy(ROOT / "config" / "golden_priority.yaml")
    queries = _load_watchlist_people_queries()
    for name in policy["people"]:
        rows = [q for q in queries if str(q.get("watch_person") or "").casefold() == name.casefold()]
        assert len(rows) >= 3
        by_format = {str(q.get("leader_format") or ""): str(q.get("query") or "").casefold() for q in rows}
        assert "panel" in by_format["voice"]
        assert "newsletter" in by_format["social_post"]
        assert "testimony" in by_format["social_post"]
        assert "philosophy of mind" in by_format["voice"]
        assert "cognitive science" in by_format["social_post"]
        assert "quantum" in by_format["activity"]
        assert "subjective experience" in by_format["voice"]
        assert "hard problem of consciousness" in by_format["voice"]
        assert "singularity" in by_format["activity"]


def test_golden_lane_includes_additional_existing_public_youtube_channels():
    sources = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
    watchlist = yaml.safe_load((ROOT / "config" / "leader_watchlist.yaml").read_text(encoding="utf-8"))
    base = {str(x.get("name")): x for x in sources.get("youtube_channels", [])}
    golden = {str(x.get("name")): x for x in watchlist.get("youtube_channels", [])}
    expected = {"OpenAI", "Google DeepMind", "NVIDIA", "TED", "Y Combinator", "MIT CSAIL", "a16z"}
    assert expected <= set(golden)
    for name in expected:
        merged = base.get(name) or golden[name]
        assert merged.get("channel_id") or merged.get("handle")
        assert "api_key" not in merged


def test_golden_priority_recognizes_configured_expert_podcast_rss_items():
    policy = load_golden_priority_policy(ROOT / "config" / "golden_priority.yaml")
    result = apply_golden_priority(
        [{
            "title": "A new conversation about frontier AI",
            "summary": "Lex Fridman speaks with Sam Altman about AI systems and the future.",
            "source": "Lex Fridman Podcast",
            "source_type": "expert_interviews",
            "content_type": "interviews_podcasts",
            "published": "2026-12-10T12:00:00Z",
            "link": "https://lexfridman.com/example",
        }],
        policy,
    )
    assert result[0]["golden_priority"] is True
    assert result[0]["leader"] == "Sam Altman"

def test_golden_coverage_report_counts_people_sources_and_query_formats(tmp_path):
    policy = load_golden_priority_policy(ROOT / "config" / "golden_priority.yaml")
    plan = [
        {"watch_person": "Sam Altman", "leader_format": "voice"},
        {"watch_person": "Sam Altman", "leader_format": "social_post"},
        {"watch_person": "Dario Amodei", "leader_format": "voice"},
    ]
    raw = [
        {"title": "Sam Altman interview on AI", "watch_person": "Sam Altman"},
        {"title": "A Dario Amodei discussion", "leader": "Dario Amodei"},
    ]
    tagged = [
        {
            "title": "Sam Altman interview on AI",
            "watch_person": "Sam Altman",
            "golden_priority": True,
            "source": "Lex Fridman Podcast",
            "source_type": "expert_interviews",
            "content_type": "interview",
            "published": "2026-12-10T12:00:00Z",
            "link": "https://example.org/sam",
        },
    ]
    report = build_golden_coverage_report(
        raw, tagged, policy, query_plan=plan,
        youtube_channels=[{"name": "TED"}],
        rss_sources=[{"name": "Lex Fridman Podcast"}],
        run_id="unit-test",
        generated_at="2026-12-10T12:00:00+00:00",
    )
    assert report["people_total"] == 21
    assert report["people_with_qualifying_candidates"] == 1
    assert report["people_observed_coverage_percent"] == 4.8
    sam = next(row for row in report["people"] if row["person"] == "Sam Altman")
    assert sam["planned_queries"] == 2
    assert sam["raw_mentions"] == 1
    assert sam["qualifying_candidates"] == 1
    assert report["qualifying_candidates_by_source"] == {"Lex Fridman Podcast": 1}
    assert report["interpretation"]["not_a_recall_measure"] is True
    path = write_golden_coverage_report(report, tmp_path / "coverage.json")
    assert path.exists()
    assert '"run_id": "unit-test"' in path.read_text(encoding="utf-8")


def test_golden_coverage_does_not_call_missing_results_source_failures():
    policy = load_golden_priority_policy(ROOT / "config" / "golden_priority.yaml")
    report = build_golden_coverage_report([], [], policy, query_plan=[])
    assert report["people_with_qualifying_candidates"] == 0
    assert report["interpretation"]["source_attempt_status"] == "not_instrumented_by_current_fetcher_contract"
    assert report["interpretation"]["no_result_does_not_mean_source_unavailable"] is True



def test_deferred_golden_candidates_cannot_reenter_recovery_paths():
    from main import _non_golden_recovery_candidates

    candidates = [
        {"title": "selected Golden", "golden_priority": True},
        {"title": "deferred Golden", "golden_priority": True},
        {"title": "ordinary expert interview", "content_type": "interview"},
    ]
    assert [item["title"] for item in _non_golden_recovery_candidates(candidates)] == [
        "ordinary expert interview"
    ]

def test_golden_priority_preserves_subjective_experience_without_ai_or_consciousness_keyword():
    story = {
        "golden_priority": True,
        "content_type": "interview",
        "category": "mind",
        "title": "Anil Seth on subjective experience",
        "summary": "A discussion of phenomenology, first-person experience and embodied cognition.",
    }
    assert _technology_relevant(story) is True



def test_unverified_social_post_is_not_promoted_to_golden_priority():
    policy = load_golden_priority_policy(ROOT / "config" / "golden_priority.yaml")
    item = {
        "title": "Sam Altman posted about the future of AI",
        "summary": "A discussion of artificial intelligence and its societal implications.",
        "watch_person": "Sam Altman",
        "content_type": "social_post",
        "published": "2026-12-18T10:00:00Z",
    }
    result = apply_golden_priority([item], policy)
    assert "golden_priority" not in result[0]


def test_verified_reported_statement_is_promoted_with_reported_origin():
    policy = load_golden_priority_policy(ROOT / "config" / "golden_priority.yaml")
    item = {
        "title": "Sam Altman says AI could change the economy",
        "summary": "The OpenAI CEO said artificial intelligence will affect productivity and work.",
        "watch_person": "Sam Altman",
        "content_type": "reported_statement",
        "reported_statement_verified": True,
        "statement_origin": "reported",
        "source_author": "The Verge",
        "source_domain": "www.theverge.com",
        "source_tier": 2,
        "published": "2026-12-18T10:00:00Z",
    }
    result = apply_golden_priority([item], policy)
    assert result[0]["golden_priority"] is True
    assert result[0]["statement_origin"] == "reported"


def test_verified_primary_social_post_is_promoted_only_for_matching_author():
    policy = load_golden_priority_policy(ROOT / "config" / "golden_priority.yaml")
    item = {
        "title": "A new post outlines the future of AI",
        "summary": "The post discusses frontier AI systems and their implications for society.",
        "watch_person": "Yann LeCun",
        "content_type": "social_post",
        "direct_post_verified": True,
        "statement_origin": "direct",
        "source_author": "Yann LeCun",
        "source_domain": "x.com",
        "published": "2026-12-18T10:00:00Z",
    }
    result = apply_golden_priority([item], policy)
    assert result[0]["golden_priority"] is True
    assert result[0]["statement_origin"] == "direct"


def test_voice_recovery_cannot_resurrect_deferred_golden_candidates(monkeypatch):
    import main as pipeline

    observed = {}

    def select_voice_candidates(pool, *, existing_ids, max_items):
        observed["titles"] = [item["title"] for item in pool]
        return list(pool[:max_items])

    monkeypatch.setattr(pipeline, "choose_voices_candidate", select_voice_candidates)
    monkeypatch.setattr(pipeline, "_safe_summarize", lambda _item, _fn: {"summary": "validated"})
    pool = [
        {"title": "Deferred Golden", "golden_priority": True},
        {"title": "Ordinary voice candidate", "content_type": "interview"},
    ]
    recovered = pipeline._voice_lane_recovery([], pool, lambda _item: None)
    assert observed["titles"] == ["Ordinary voice candidate"]
    assert [item["title"] for item, _summary in recovered] == ["Ordinary voice candidate"]



def test_unverified_analytical_leader_signal_is_not_promoted_to_golden_priority():
    policy = load_golden_priority_policy(ROOT / "config" / "golden_priority.yaml")
    item = {
        "title": "Sam Altman comments on AI and the economy",
        "summary": "An analytical news article discusses artificial intelligence and economic policy.",
        "watch_person": "Sam Altman",
        "content_type": "leader_signal",
        "leader_signal_classification": {"accepted": True, "analytical": True, "context": True},
        "published": "2026-12-18T10:00:00Z",
    }
    result = apply_golden_priority([item], policy)
    assert "golden_priority" not in result[0]



def test_primary_authored_op_ed_is_not_mislabeled_as_secondary_reporting():
    policy = load_golden_priority_policy(ROOT / "config" / "golden_priority.yaml")
    item = {
        "title": "An essay by Sam Altman on the future of AI",
        "summary": "The essay discusses artificial intelligence and economic productivity.",
        "watch_person": "Sam Altman",
        "content_type": "direct_statement",
        "primary_statement_verified": True,
        "statement_origin": "direct",
        "source_author": "Sam Altman",
        "source_domain": "www.theverge.com",
        "source_tier": 2,
        "published": "2026-12-18T10:00:00Z",
    }
    result = apply_golden_priority([item], policy)
    assert result[0]["golden_priority"] is True
    assert result[0]["statement_origin"] == "direct"
