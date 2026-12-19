"""Regression tests for editorial quality, deduplication, routing, and feedback hardening."""
from __future__ import annotations

import src.llm_router_light as router
import src.production_router_policy as policy
from src import fetch_google_news, publication_guard, telegram_feedback
from src.editorial_quality_policy import (
    editorial_fields_ok,
    has_disallowed_foreign_script,
    has_mistranslated_scientific_unit,
    persian_editorial_naturalness_issues,
    terminology_safety_ok,
)


def test_foreign_script_leaks_are_rejected():
    for sample in (
        "الون ماسک در پاسخ به گزارش ر이터ز درباره چیپ‌های هوش مصنوعی",
        "سرمایه‌گذاری ۱۰۰ میلیون دلاری 白 در استارتاپ",
        "اریک نгуین در گفتگو درباره بیوسکیوریتی",
        "حمله عامل ศ به مخزن",
    ):
        assert has_disallowed_foreign_script(sample) is True
        assert terminology_safety_ok(sample) is False
        assert editorial_fields_ok(sample, "خلاصه معتبر فارسی درباره مدل جدید.", "پیامد مهم برای ارزیابی مدل‌ها.") is False
        issues = persian_editorial_naturalness_issues(sample, "خلاصه معتبر فارسی.", "پیامد مهم فارسی.")
        assert "disallowed_foreign_script" in issues


def test_clean_persian_and_latin_names_still_pass():
    title = "پژوهشگران OpenAI روش جدیدی برای ارزیابی مدل‌های استدلالی معرفی کردند"
    summary = "این پژوهش با حجم نمونه N = 1185 نشان می‌دهد دقت ارزیابی در آزمون‌های واقعی بهبود یافته است."
    why = "این نتیجه باعث کاهش خطاهای استقرار در سیستم‌های حساس می‌شود."
    assert has_disallowed_foreign_script(f"{title} {summary} {why}") is False
    assert terminology_safety_ok(f"{title} {summary} {why}") is True
    assert editorial_fields_ok(title, summary, why) is True


def test_mistranslated_scientific_unit_is_rejected():
    bad = "سفر به کهکشان با شتاب یک گرامی (۱g) در طول عمر انسان ممکن است."
    assert has_mistranslated_scientific_unit(bad) is True
    assert terminology_safety_ok(bad) is False
    issues = persian_editorial_naturalness_issues("تیتر معتبر فارسی", bad, "پیامد مهم برای پژوهش فضایی.")
    assert any(code.startswith("mistranslated_scientific_unit:") for code in issues)


def test_publication_guard_blocks_exact_duplicates_during_people_bootstrap(monkeypatch):
    existing = [
        {
            "title": "نیک بستروم: توقف توسعه هوش مصنوعی با هزینه همراه است",
            "link": "https://example.com/bostrom-pause",
            "summary": "خلاصه قبلی",
            "people_lane": True,
            "person_name": "Nick Bostrom",
        }
    ]
    monkeypatch.setattr(publication_guard, "_load_records", lambda: existing)
    monkeypatch.setattr(publication_guard, "_publication_index", lambda: publication_guard.cached_publication_index(existing, cache_key=("phase2-test",)))

    allowed, reason = publication_guard.check_before_publish(
        "نیک بستروم: توقف توسعه هوش مصنوعی با هزینه همراه است\nخلاصه تکراری",
        source_link="https://other.example.com/copy",
        candidate={"people_lane": True, "people_bootstrap": True, "person_name": "Sam Altman"},
    )
    assert allowed is False
    assert reason == "exact_story_title_already_published"

    allowed_url, reason_url = publication_guard.check_before_publish(
        "عنوان کاملاً متفاوت درباره یک مقاله جدید\nخلاصه متفاوت",
        source_link="https://example.com/bostrom-pause",
        candidate={"people_lane": True, "people_bootstrap": True, "person_name": "Sam Altman"},
    )
    assert allowed_url is False
    assert reason_url == "canonical_url_already_published"


def test_telegram_feedback_persists_why_important_fallback():
    store = telegram_feedback._default_store()
    telegram_feedback.register_post(
        store,
        {"chat_id": -1001, "message_id": 42, "date": 1700000000},
        {"title": "عنوان خبر", "summary": "خلاصه خبر", "why_important": "چرایی خبر"},
    )
    record = store["messages"]["-1001:42"]
    assert record["why_it_matters"] == "چرایی خبر"


def test_router_demotes_models_with_invalid_response_history(monkeypatch):
    router._PRODUCTION_POLICY_APPLIED = False
    router._PRODUCTION_CIRCUIT_BREAKER_INSTALLED = False
    policy._install_production_circuit_breaker()
    monkeypatch.setenv("RADAR_PRODUCTION_MODE", "1")
    monkeypatch.delenv("OMNIROUTE_BASE_URL", raising=False)
    monkeypatch.delenv("RADAR_ENABLE_OPENROUTER_FREE_ROUTER", raising=False)
    monkeypatch.delenv("RADAR_ENABLE_HF_FALLBACK", raising=False)
    monkeypatch.setattr(router, "_DISABLED_FAMILIES", set())
    monkeypatch.setattr(router, "_MODEL_DISABLED_UNTIL", {})
    monkeypatch.setattr(router, "_MODEL_DISABLED_REASON", {})
    monkeypatch.setattr(policy, "_OPENROUTER_DISABLED_NAMESPACES", set())
    monkeypatch.setattr(
        policy,
        "_load_health",
        lambda: {
            "models": {
                "openrouter:broken/model:free": {
                    "failures": 1,
                    "disabled_until": 0,
                    "last_error": "invalid_response",
                }
            },
            "providers": {},
        },
    )

    calls = []

    class FakeResponse:
        def __init__(self, model: str):
            self.model = model
            self.choices = [type("C", (), {"message": type("M", (), {"content": '{"title":"ok"}'})()})()]

    def fake_call_direct(_router, deployment, _sys, _usr, **_kwargs):
        dep_id = deployment["model_info"]["id"]
        calls.append(dep_id)
        return FakeResponse(dep_id)

    deployments = [
        {"model_name": "radar-1", "model_info": {"id": "openrouter:broken/model:free"}},
        {"model_name": "radar-2", "model_info": {"id": "groq:healthy/model"}},
    ]
    monkeypatch.setattr(router, "_get_litellm_router", lambda: object())
    monkeypatch.setattr(router, "_litellm_model_list", lambda: deployments)
    monkeypatch.setattr(router, "_call_direct_deployment", fake_call_direct)
    monkeypatch.setattr(policy, "_openrouter_free_request_allowed", lambda _dep: True)

    result, provider = router._call_litellm("system", "user")

    assert result == '{"title":"ok"}'
    assert provider == "groq:healthy/model"
    assert calls == ["groq:healthy/model"]


def test_google_news_does_not_stamp_secondary_articles_as_interview(monkeypatch):
    class FakeEntry:
        def __init__(self):
            self.title = "Tech outlet reports on Yann LeCun claim"
            self.summary = "A secondary report mentions an unverified claim."
            self.link = "https://news.google.com/rss/articles/test123"
            self.published_parsed = None
            self.source = {"title": "VnExpress International", "href": "https://e.vnexpress.net"}

        def get(self, key, default=None):
            return getattr(self, key, default)

    class FakeFeed:
        entries = [FakeEntry()]

    monkeypatch.setattr(fetch_google_news, "_parse_feed", lambda _url: FakeFeed())

    _q, items, error = fetch_google_news._collect_query(
        {
            "query": "Yann LeCun interview",
            "category": "ai",
            "content_type": "interview",
            "watch_person": "Yann LeCun",
            "tier": 3,
        },
        cutoff=None,
    )
    assert error is None
    assert len(items) == 1
    assert items[0]["content_type"] == "leader_signal"
