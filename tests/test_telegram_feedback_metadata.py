from src.telegram_feedback import register_post


def test_register_post_persists_source_time_and_canonical_provenance():
    store = {"messages": {}}
    delivery = {"chat_id": -100123, "message_id": 77, "date": 1796680000}
    item = {
        "title": "A current AI research result",
        "source": "Google News (Nature)",
        "source_name": "Nature",
        "source_domain": "nature.com",
        "source_tier": 1,
        "source_type": "research",
        "content_type": "research",
        "published": "2026-12-07T10:15:00+00:00",
        "link": "https://www.nature.com/articles/example",
        "canonical_url": "https://www.nature.com/articles/example",
        "discovery_link": "https://news.google.com/rss/articles/example",
        "mission_area": "ai_core",
        "editorial_lane": "technical_trend",
        "technical_trend_score": 91.5,
    }

    register_post(store, delivery, item)
    record = store["messages"]["-100123:77"]

    assert record["posted_at"] == 1796680000
    assert record["source_published_at"] == "2026-12-07T10:15:00+00:00"
    assert record["canonical_url"] == "https://www.nature.com/articles/example"
    assert record["discovery_url"] == "https://news.google.com/rss/articles/example"
    assert record["source_domain"] == "nature.com"
    assert record["source_tier"] == 1
    assert record["editorial_lane"] == "technical_trend"


def test_register_post_remains_backward_compatible_without_source_timestamp():
    store = {"messages": {}}
    register_post(
        store,
        {"chat_id": -100123, "message_id": 78, "date": 1796680001},
        {"title": "Legacy item", "link": "https://example.com/story"},
    )
    record = store["messages"]["-100123:78"]
    assert record["title"] == "Legacy item"
    assert "source_published_at" not in record
    assert record["canonical_url"] == "https://example.com/story"


def test_google_news_wrapper_is_retained_as_discovery_not_canonical_url():
    store = {"messages": {}}
    wrapper = "https://news.google.com/rss/articles/example"
    register_post(
        store,
        {"chat_id": -100123, "message_id": 79, "date": 1796680002},
        {"title": "Aggregator-discovered story", "link": wrapper, "canonical_url": wrapper},
    )
    record = store["messages"]["-100123:79"]
    assert "canonical_url" not in record
    assert record["discovery_url"] == wrapper
