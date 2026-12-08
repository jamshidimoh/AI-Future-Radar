# ruff: noqa: I001
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_temporal_trend_queries_cover_current_frontier_gaps():
    queries = (ROOT / "config/radar_google_news_queries.yaml").read_text(encoding="utf-8")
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
        "Philosophy of mind and machine consciousness",
        "Philosophy of science and AI epistemology",
        "Strategic technology foresight and future scenarios",
    }
    for name in expected:
        marker = f'- name: "{name}"'
        assert marker in queries
        start = queries.index(marker)
        next_query = queries.find("\n  - name:", start + len(marker))
        block = queries[start:] if next_query < 0 else queries[start:next_query]
        assert "curated_discovery: true" in block


def test_leader_cooldown_reflects_recent_40_post_saturation_audit():
    policy = (ROOT / "config/selection_policy.yaml").read_text(encoding="utf-8")
    assert "people_person_cooldown_publications: 12" in policy
