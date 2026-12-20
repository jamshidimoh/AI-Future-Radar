from src.education_source_policy import assess_source, validate_current_sources


def _src(url, status="dated_current", score=90, org=None):
    return {
        "url": url,
        "current_verified": True,
        "current_status": status,
        "authority_score": score,
        "organization": org,
    }


def test_two_independent_current_sources_are_required():
    ok, _, reason = validate_current_sources([
        _src("https://developers.google.com/a", org="google"),
        _src("https://ai.google.dev/b", org="google"),
    ])
    assert not ok
    assert "independent" in reason


def test_two_independent_current_sources_pass():
    ok, verified, reason = validate_current_sources([
        _src("https://nist.gov/a", org="nist", score=95),
        _src("https://developers.google.com/b", org="google", score=90),
    ])
    assert ok
    assert reason == "ok"
    assert len(verified) == 2


def test_maintained_official_documentation_can_be_current_without_embedded_year():
    result = assess_source(
        url="https://developers.google.com/machine-learning/glossary",
        reachable=True,
        detected_year=None,
        declared_year=None,
    )
    assert result["current"] is True
    assert result["status"] == "maintained_current"


def test_old_detected_date_overrides_newer_declared_year():
    result = assess_source(
        url="https://example.edu/old-paper",
        reachable=True,
        detected_year=2024,
        declared_year=2026,
    )
    assert result["current"] is False
    assert result["status"] == "outdated"


def test_anthropic_agent_evals_is_current_despite_historical_page_date_noise():
    result = assess_source(
        url="https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents",
        reachable=True,
        detected_year=2025,
        declared_year=2026,
    )
    assert result["current"] is True
    assert result["status"] == "dated_current"
    assert result["year"] == 2026


def test_unrelated_outdated_source_remains_rejected():
    result = assess_source(
        url="https://example.com/old-education-source",
        reachable=True,
        detected_year=2024,
        declared_year=2024,
    )
    assert result["current"] is False
    assert result["status"] == "outdated"



def test_new_official_education_sources_survive_historical_page_date_noise():
    urls = [
        "https://platform.openai.com/docs/guides/agent-evals",
        "https://platform.openai.com/docs/guides/tools-computer-use",
        "https://ai.google.dev/gemini-api/docs/computer-use",
        "https://platform.openai.com/docs/guides/realtime",
        "https://ai.google.dev/gemini-api/docs/live",
        "https://platform.openai.com/docs/guides/structured-outputs",
        "https://ai.google.dev/gemini-api/docs/structured-output",
        "https://platform.openai.com/docs/guides/safety-best-practices",
    ]
    for url in urls:
        result = assess_source(
            url=url,
            reachable=True,
            detected_year=2024,
            declared_year=2026,
        )
        assert result["current"] is True, url
        assert result["status"] == "dated_current", url
        assert result["year"] == 2026, url


def test_unrelated_outdated_official_looking_url_is_not_globally_overridden():
    result = assess_source(
        url="https://platform.openai.com/docs/archive/obsolete-model",
        reachable=True,
        detected_year=2024,
        declared_year=2026,
    )
    assert result["current"] is False
    assert result["status"] == "outdated"



def test_verified_2026_source_is_preferred_when_authority_is_equal():
    from src.education_source_policy import validate_current_sources

    ok, verified, reason = validate_current_sources([
        _src("https://nist.gov/guide-2025", org="nist", score=95),
        {**_src("https://hai.stanford.edu/guide-2026", org="stanford", score=95), "year": 2026},
    ])
    assert ok, reason
    assert verified[0]["year"] == 2026


def test_declared_2026_year_on_maintained_page_is_not_treated_as_verified_freshness():
    from src.education_source_policy import verified_source_year

    source = {**_src("https://developers.google.com/ai", org="google"), "current_status": "maintained_current", "year": 2026}
    assert verified_source_year(source) == 0


def test_tier_one_authority_wins_over_tier_four_when_scores_and_freshness_match():
    from src.education_source_policy import validate_current_sources

    tier_four = {**_src("https://example.org/guide", org="example", score=90), "authority_tier": 4}
    tier_one = {**_src("https://nist.gov/guide", org="nist", score=90), "authority_tier": 1}
    ok, verified, reason = validate_current_sources([tier_four, tier_one])
    assert ok, reason
    assert verified[0]["authority_tier"] == 1


def test_current_stanford_ai_index_is_recognized_as_maintained():
    result = assess_source(
        url="https://hai.stanford.edu/ai-index/2026-ai-index-report/technical-performance",
        reachable=True,
        detected_year=None,
        declared_year=None,
    )
    assert result["current"] is True
    assert result["status"] == "maintained_current"
    assert result["organization"] == "stanford"


def test_helm_maintenance_mode_is_not_mistaken_for_active_current_documentation():
    result = assess_source(
        url="https://crfm.stanford.edu/helm/latest/",
        reachable=True,
        detected_year=None,
        declared_year=None,
    )
    assert result["current"] is False


def test_vibe_coding_reference_has_explicit_reviewed_year_override():
    result = assess_source(
        url="https://martinfowler.com/bliki/VibeCoding.html",
        reachable=True,
        detected_year=None,
        declared_year=None,
    )
    assert result["current"] is True
    assert result["year"] == 2025


def test_reviewed_university_sources_pass_authoritative_current_gate():
    sources = [
        {
            "name": "FAU Artificial Intelligence I WS26/27",
            "url": "https://www.fau.tv/series/artificial-intelligence-i-ws2627-w26",
            "current_verified": True,
            "current_status": "dated_current",
            "year": 2026,
        },
        {
            "name": "University of Bologna Fundamentals of AI 2026/27",
            "url": "https://www.unibo.it/en/study/course-units-transferable-skills-moocs/course-unit-catalogue/course-unit/2026/542775",
            "current_verified": True,
            "current_status": "dated_current",
            "year": 2026,
        },
    ]
    ok, valid, reason = validate_current_sources(sources)
    assert ok is True, reason
    assert len(valid) == 2
