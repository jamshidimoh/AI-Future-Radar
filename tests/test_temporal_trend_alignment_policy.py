from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def test_temporal_trend_queries_cover_current_frontier_gaps():
    queries = yaml.safe_load(
        (ROOT / "config/radar_google_news_queries.yaml").read_text(encoding="utf-8")
    )["google_news_queries"]
    by_name = {row["name"]: row for row in queries}
    expected = {
        "AI agent interoperability and shared protocols",
        "Open deep-research agents",
        "Agentic scientific literature workflows",
        "Open-weight models for agentic software and research",
        "Frontier benchmarks for AI agents and research code",
        "Nature Machine Intelligence frontier research",
        "Large-scale genome editing and CRISPR",
        "Robotics and embodied AI research",
        "Quantum error correction and fault-tolerant computing",
        "AI compute, semiconductor and power infrastructure",
    }
    assert expected <= set(by_name)
    assert all(by_name[name].get("curated_discovery") is True for name in expected)


def test_leader_cooldown_reflects_recent_40_post_saturation_audit():
    policy = yaml.safe_load(
        (ROOT / "config/selection_policy.yaml").read_text(encoding="utf-8")
    )
    assert policy["selection"]["people_person_cooldown_publications"] == 12
