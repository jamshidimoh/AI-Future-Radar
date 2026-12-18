from src.fetch_google_news import (
    _collect_query,
    _expand_leader_signal_queries,
    _has_leader_signal_evidence,
    _load_watchlist_people_queries,
    classify_leader_signal,
)


def test_leader_signal_expansion_is_person_agnostic():
    queries = [
        {"query": "Elon Musk AI xAI future interview", "watch_person": "Elon Musk", "category": "ai", "tier": 1, "content_type": "interview"},
        {"query": "Yuval Noah Harari AI future interview", "watch_person": "Yuval Noah Harari", "category": "future", "tier": 1, "content_type": "interview"},
        {"query": "David Chalmers AI consciousness interview", "watch_person": "David Chalmers", "category": "mind", "tier": 1, "content_type": "interview"},
    ]
    expanded = _expand_leader_signal_queries(queries)
    companions = [q for q in expanded if q.get("content_type") == "social_post"]
    assert len(expanded) == len(queries) * 3
    assert {q["watch_person"] for q in companions} == {"Elon Musk", "Yuval Noah Harari", "David Chalmers"}
    assert all(q.get("leader_discovery") is True for q in companions)
    assert all(q.get("curated_discovery") is True for q in companions)
    assert all("tweet" in q["query"] or "statement" in q["query"] for q in companions)
    voice_queries = [q for q in expanded if q.get("content_type") == "interview"]
    assert all("podcast" in q["query"] for q in voice_queries)
    assert all("artificial intelligence" in q["query"] or "AI" in q["query"] for q in voice_queries)


def test_leader_query_order_does_not_use_numeric_person_priority():
    queries = [
        {"query": "Sam Altman AI future interview", "watch_person": "Sam Altman", "category": "ai", "tier": 1, "content_type": "interview", "leader_query_priority": 100},
        {"query": "Elon Musk AI future interview", "watch_person": "Elon Musk", "category": "ai", "tier": 1, "content_type": "interview", "leader_query_priority": 1},
    ]
    expanded = _expand_leader_signal_queries(queries)
    assert [q["watch_person"] for q in expanded[:3]] == ["Elon Musk", "Elon Musk", "Elon Musk"]
    assert [q["watch_person"] for q in expanded[3:6]] == ["Sam Altman", "Sam Altman", "Sam Altman"]



def test_every_watchlist_person_gets_voice_and_social_discovery():
    generated = _load_watchlist_people_queries()
    people = {q["watch_person"] for q in generated}
    expanded = _expand_leader_signal_queries(generated)
    assert len(people) >= 40
    assert len(expanded) <= 220
    per_person = {}
    for query in expanded:
        per_person.setdefault(query["watch_person"], set()).add(query["content_type"])
    assert people.issubset(per_person)
    assert all({"interview", "social_post", "leader_signal"}.issubset(per_person[name]) for name in people)


def test_social_query_does_not_prove_direct_authorship_without_primary_source():
    result = classify_leader_signal(
        "A new post outlines the future of AI",
        "The post discusses frontier AI systems and their implications for society.",
        "Yann LeCun",
        query_context='"Yann LeCun" (tweet OR post OR statement) (AI OR AGI OR technology OR future)',
        content_type="social_post",
    )
    # It may remain available to ordinary editorial review, but the query alone
    # cannot prove direct authorship or qualify it for the Golden statement lane.
    assert result["accepted"] is True
    assert result["direct_post"] is False
    assert result["reported_statement"] is False
    assert result["primary_authored_statement"] is False


def test_primary_social_post_requires_matching_author_and_platform():
    query = '"Yann LeCun" (tweet OR post OR statement) (AI OR AGI OR technology OR future)'
    direct = classify_leader_signal(
        "A new post outlines the future of AI",
        "The post discusses frontier AI systems and their implications for society.",
        "Yann LeCun", query_context=query, content_type="social_post",
        source_domain="x.com", source_author="Yann LeCun",
    )
    wrong_author = classify_leader_signal(
        "A new post outlines the future of AI",
        "The post discusses frontier AI systems and their implications for society.",
        "Yann LeCun", query_context=query, content_type="social_post",
        source_domain="x.com", source_author="AI News Desk",
    )
    assert direct["accepted"] is True
    assert direct["direct_post"] is True
    assert direct["reported_statement"] is False
    assert wrong_author["direct_post"] is False
    assert wrong_author["reported_statement"] is False


def test_media_reporting_is_not_mislabeled_as_direct_social_post():
    result = classify_leader_signal(
        "Sam Altman says AI could change the economy",
        "The OpenAI CEO said artificial intelligence will affect productivity and work.",
        "Sam Altman",
        query_context='"Sam Altman" (tweet OR post OR statement) (AI OR AGI OR technology OR future)',
        content_type="social_post",
        source_domain="www.theverge.com", source_author="The Verge",
    )
    assert result["accepted"] is True
    assert result["direct_post"] is False
    assert result["reported_statement"] is True


def test_google_news_social_query_preserves_statement_origin_and_byline(monkeypatch):
    import time

    class Feed:
        entries = [{
            "title": "Sam Altman says AI could change the economy",
            "summary": "The OpenAI CEO said artificial intelligence will affect productivity and work.",
            "link": "https://news.google.com/rss/articles/example",
            "published_parsed": time.gmtime(1797500000),
            "author": "The Verge",
            "source": {"title": "The Verge", "href": "https://www.theverge.com/"},
        }]

    monkeypatch.setattr("src.fetch_google_news._parse_feed", lambda _url: Feed())
    query = {
        "query": '"Sam Altman" (tweet OR post OR statement) (AI OR AGI OR technology OR future)',
        "watch_person": "Sam Altman", "category": "ai", "tier": 1,
        "content_type": "social_post", "leader_format": "social_post", "leader_discovery": True,
    }
    _, items, error = _collect_query(query, 0)
    assert error is None
    assert len(items) == 1
    assert items[0]["content_type"] == "reported_statement"
    assert items[0]["statement_origin"] == "reported"
    assert items[0]["reported_statement_verified"] is True
    assert items[0]["direct_post_verified"] is False
    assert items[0]["primary_statement_verified"] is False
    assert items[0]["source_author"] == "The Verge"
    assert items[0]["source_domain"] == "www.theverge.com"


def test_google_news_primary_social_result_is_verified_only_with_matching_byline(monkeypatch):
    import time

    class Feed:
        entries = [{
            "title": "A new post outlines the future of AI",
            "summary": "The post discusses frontier AI systems and their implications for society.",
            "link": "https://news.google.com/rss/articles/example",
            "published_parsed": time.gmtime(1797500000),
            "author": "Yann LeCun",
            "source": {"title": "X", "href": "https://x.com/"},
        }]

    monkeypatch.setattr("src.fetch_google_news._parse_feed", lambda _url: Feed())
    query = {
        "query": '"Yann LeCun" (tweet OR post OR statement) (AI OR AGI OR technology OR future)',
        "watch_person": "Yann LeCun", "category": "ai", "tier": 1,
        "content_type": "social_post", "leader_format": "social_post", "leader_discovery": True,
    }
    _, items, error = _collect_query(query, 0)
    assert error is None
    assert len(items) == 1
    assert items[0]["content_type"] == "social_post"
    assert items[0]["statement_origin"] == "direct"
    assert items[0]["direct_post_verified"] is True
    assert items[0]["primary_statement_verified"] is True
    assert items[0]["source_tier"] == 1


def test_base_queries_without_leaders_are_unchanged():
    queries = [{"query": "AI drug discovery breakthrough", "category": "genetics", "tier": 1, "content_type": "research"}]
    assert _expand_leader_signal_queries(queries) == queries


def test_weak_leader_mention_is_not_signal_evidence():
    assert not _has_leader_signal_evidence(
        "List of the Famous CEOs and Billionaires Who Have Attended Burning Man",
        "A list of executives and billionaires who attended the event.",
    )


def test_substantive_leader_statement_is_signal_evidence():
    assert _has_leader_signal_evidence(
        "Elon Musk criticizes EU technology regulation",
        "Musk said the policy could hinder technology development.",
    )


def test_strategic_leader_activity_signal_is_kept_across_people():
    cases = [
        ("Musk defends AI data centers, slams EU rules at G20", "Elon Musk criticized European regulation affecting AI data centers and technology companies."),
        ("Sam Altman says AI adoption is slower than expected", "The OpenAI CEO says the economy is taking longer to adapt to artificial intelligence."),
        ("Jensen Huang outlines the future of AI infrastructure", "NVIDIA's CEO discusses computing, chips and the long-term AI infrastructure outlook."),
    ]
    for title, summary in cases:
        result = classify_leader_signal(title, summary)
        assert result["accepted"] is True
        assert result["context"] is True


def test_substantive_interview_signal_is_kept_across_content_families():
    cases = [
        ("Fei-Fei Li interview on the future of AI and robotics", "A substantive podcast conversation about AI research, robotics and education."),
        ("Yuval Noah Harari discusses AI and social rules", "A long-form conversation about how artificial intelligence may reshape society, intimacy and governance."),
        ("David Chalmers on AI consciousness", "A discussion of artificial intelligence consciousness and what it could mean for science."),
        ("Ray Kurzweil on the technological singularity", "A discussion of long-term AI predictions, the singularity and future technology."),
    ]
    for title, summary in cases:
        result = classify_leader_signal(title, summary)
        assert result["accepted"] is True
        assert result["context"] is True
        assert result["interview"] or result["analytical"]


def test_non_substantive_ceo_story_is_rejected():
    result = classify_leader_signal(
        "List of the Famous CEOs and Billionaires Who Have Attended Burning Man",
        "A list of executives and billionaires who attended the event.",
    )
    assert result["accepted"] is False


def test_strategic_analysis_without_person_name_is_kept():
    result = classify_leader_signal(
        "Why the AI economy is like a bad dating app",
        "An analysis of the AI economy, enterprise adoption and the implications for work and business.",
    )
    assert result["accepted"] is True
    assert result["analytical"] is True
    assert result["context"] is True


def test_named_watch_query_recovers_sparse_google_news_snippet():
    result = classify_leader_signal(
        "The full conversation is now available",
        "A long-form discussion covers frontier AI systems and their future implications.",
        "Sam Altman",
        query_context='"Sam Altman" (interview OR podcast OR future OR artificial intelligence)',
        content_type="social_post",
    )
    assert result["accepted"] is True
    assert result["direct_post"] is False
    assert result["reported_statement"] is False
    assert result["primary_authored_statement"] is False
    assert result["person_signal"] is False
    assert result["query_person_signal"] is True


def test_strong_context_uses_word_boundaries():
    result = classify_leader_signal(
        "The full conversation is now available",
        "A long-form discussion covers unrelated business topics.",
    )
    assert result["technology_context"] is False
    assert result["accepted"] is False


def test_named_watch_query_does_not_rescue_non_ai_query():
    result = classify_leader_signal(
        "The full conversation is now available",
        "A long-form discussion covers unrelated business topics.",
        "Sam Altman",
        query_context='"Sam Altman" (interview OR podcast)',
        content_type="interview",
    )
    assert result["accepted"] is False



def test_byline_matching_the_watched_person_is_primary_authorship_on_a_publisher_site():
    query = '"Sam Altman" (tweet OR post OR statement) (AI OR AGI OR technology OR future)'
    result = classify_leader_signal(
        "An essay by Sam Altman on the future of AI",
        "The essay discusses artificial intelligence and economic productivity.",
        "Sam Altman", query_context=query, content_type="social_post",
        source_domain="www.theverge.com", source_author="Sam Altman",
    )
    assert result["accepted"] is True
    assert result["direct_post"] is False
    assert result["primary_authored_statement"] is True
    assert result["reported_statement"] is False



def test_google_news_byline_authorship_is_published_as_direct_statement(monkeypatch):
    import time

    class Feed:
        entries = [{
            "title": "An essay by Sam Altman on the future of AI",
            "summary": "The essay discusses artificial intelligence and economic productivity.",
            "link": "https://news.google.com/rss/articles/example",
            "published_parsed": time.gmtime(1797500000),
            "author": "Sam Altman",
            "source": {"title": "The Verge", "href": "https://www.theverge.com/"},
        }]

    monkeypatch.setattr("src.fetch_google_news._parse_feed", lambda _url: Feed())
    query = {
        "query": '"Sam Altman" (tweet OR post OR statement) (AI OR AGI OR technology OR future)',
        "watch_person": "Sam Altman", "category": "ai", "tier": 1,
        "content_type": "social_post", "leader_format": "social_post", "leader_discovery": True,
    }
    _, items, error = _collect_query(query, 0)
    assert error is None
    assert len(items) == 1
    assert items[0]["content_type"] == "direct_statement"
    assert items[0]["statement_origin"] == "direct"
    assert items[0]["primary_statement_verified"] is True
    assert items[0]["reported_statement_verified"] is False
