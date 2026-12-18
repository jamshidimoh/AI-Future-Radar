from src.technical_trend_lane import choose_technical_trend_candidate, is_technical_trend_candidate


def test_top_technical_candidate_only():
    items = [
        {
            "title": "MCP protocol for AI agents",
            "summary": "Model Context Protocol architecture and runtime",
            "source_type": "technical",
            "source_tier": 1,
            "category": "ai",
            "published": "2026-09-15 10:00",
        },
        {
            "title": "General AI news",
            "summary": "A new model was released",
            "source_type": "news",
            "source_tier": 1,
            "category": "ai",
        },
    ]
    selected = choose_technical_trend_candidate(items)
    assert len(selected) == 1
    assert selected[0]["technical_trend_lane_selected"] is True


def test_arxiv_reddit_excluded():
    assert not is_technical_trend_candidate(
        {
            "title": "New transformer architecture",
            "summary": "AI inference architecture benchmark",
            "source": "arXiv",
            "source_type": "research",
            "source_tier": 1,
            "category": "ai",
        }
    )
    assert not is_technical_trend_candidate(
        {
            "title": "AI inference architecture discussion",
            "summary": "runtime and protocol trend",
            "source": "Reddit community",
            "source_type": "technical",
            "source_tier": 1,
            "category": "ai",
        }
    )



def test_frontier_capability_candidate_is_eligible():
    item = {
        "title": "Gemini Robotics 2 introduces a new capability for autonomous action",
        "summary": "A frontier model improves robotics performance on new situations.",
        "source": "Google DeepMind",
        "source_type": "official",
        "source_tier": 1,
        "category": "ai",
    }
    assert is_technical_trend_candidate(item)
    selected = choose_technical_trend_candidate([item])
    assert len(selected) == 1
    assert selected[0]["technical_trend_lane_selected"] is True


def test_agent_interoperability_is_a_frontier_technical_candidate():
    item = {
        "title": "Nvidia, Microsoft and OpenAI form consortium for interoperable AI agents",
        "summary": "The effort defines agent-to-agent interoperability and a shared communication protocol.",
        "source": "Reuters",
        "source_type": "news",
        "source_tier": 2,
        "category": "ai",
    }
    assert is_technical_trend_candidate(item)
    selected = choose_technical_trend_candidate([item])
    assert len(selected) == 1
    assert selected[0]["editorial_lane"] == "technical_trend"


def test_deep_research_and_scientific_literature_agents_are_eligible():
    item = {
        "title": "DR Tulu 2 is an open deep research agent",
        "summary": "The agent is trained in simulated environments for AI for science and scientific literature workflows.",
        "source": "Allen Institute for AI",
        "source_type": "research",
        "source_tier": 1,
        "category": "ai",
    }
    assert is_technical_trend_candidate(item)


def test_convergence_frontier_signals_require_an_ai_anchor():
    quantum = {
        "title": "Quantum error correction advances fault-tolerant quantum computing",
        "summary": "AI-assisted optimization improves the evaluation of logical qubits.",
        "source": "Nature",
        "source_type": "research",
        "source_tier": 1,
        "category": "quantum",
    }
    genome = {
        "title": "Large-scale genome editing with CRISPR",
        "summary": "AI-guided analysis supports precise gene editing and genome engineering.",
        "source": "Nature",
        "source_type": "research",
        "source_tier": 1,
        "category": "genetics",
    }
    assert is_technical_trend_candidate(quantum)
    assert is_technical_trend_candidate(genome)
    genome_without_ai = dict(genome, summary="A laboratory method for precise genome editing.")
    assert not is_technical_trend_candidate(genome_without_ai)


def test_cross_vendor_agent_connectivity_story_from_production_discovery_is_eligible():
    item = {
        "title": "Nvidia, Microsoft, and OpenAI team up to connect AI agents",
        "summary": "The initiative aims to connect AI agents through shared communication and interoperability standards.",
        "source": "The Verge",
        "source_type": "news",
        "source_tier": 2,
        "category": "ai",
    }
    assert is_technical_trend_candidate(item)



def test_technical_lane_breaks_equal_score_ties_in_favor_of_newer_content():
    older = {
        "title": "AI agent inference architecture and runtime",
        "summary": "A technical report on AI inference architecture and runtime efficiency.",
        "source_type": "technical",
        "source_tier": 1,
        "category": "ai",
        "published": "2026-09-01T10:00:00Z",
    }
    newer = {
        **older,
        "title": "AI agent inference architecture and runtime — newer report",
        "published": "2026-09-20T10:00:00Z",
    }
    selected = choose_technical_trend_candidate([older, newer], max_items=1)
    assert selected and selected[0]["title"] == newer["title"]
