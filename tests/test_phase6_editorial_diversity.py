from __future__ import annotations

import scripts.education_recovery as edu_recovery
from src.editorial_quality_policy import persian_editorial_naturalness_issues
from src.source_authority import resolve_source_tier
from src.topic_repetition_guard import (
    _topic_family,
    filter_topic_repetition,
    normalized_headline_stem,
)


def test_education_recovery_forces_due_when_lag_exceeds_threshold(monkeypatch):
    monkeypatch.setattr(
        edu_recovery.production_entrypoint,
        "_load_cadence",
        lambda: {"run_number": 1017, "last_education_run": 862, "last_education_slot": "manual-validation:2026-11-03"},
    )
    monkeypatch.setattr(
        edu_recovery.production_entrypoint,
        "_education_is_due",
        lambda _now, _last_slot: (False, None),
    )
    monkeypatch.setattr(edu_recovery.educational_content, "_next_lesson", lambda: ({"id": 2}, 2, 100))
    called = []

    def _fake_publish(run_number: int) -> bool:
        called.append(run_number)
        return True

    monkeypatch.setattr(edu_recovery.production_resilient_runner, "_publish_education_after_news", _fake_publish)
    monkeypatch.setattr(edu_recovery.production_entrypoint, "_save_cadence", lambda _cadence: None)

    assert edu_recovery.main() == 0
    assert called == [1017]


def test_source_authority_recognizes_primary_research_and_open_source_labs():
    for name, url in [
        ("arXiv", "https://arxiv.org/abs/2612.00001"),
        ("Hugging Face", "https://huggingface.co/blog/example"),
        ("Berkeley AI Research", "https://bair.berkeley.edu/blog/example"),
        ("Meta AI", "https://ai.meta.com/blog/example"),
        ("Mistral AI", "https://mistral.ai/news/example"),
        ("Epoch AI", "https://epoch.ai/blog/example"),
        ("Alignment Forum", "https://www.alignmentforum.org/posts/example"),
        ("Allen Institute for AI", "https://allenai.org/blog/example"),
        ("GitHub Blog", "https://github.blog/ai-and-ml/example"),
    ]:
        assert resolve_source_tier(source_name=name, source_url=url, configured_tier=3) == 1

    # Lookalike hosts remain Tier 3
    assert resolve_source_tier(source_name="arXiv", source_url="https://arxiv.org.evil.example/a", configured_tier=3) == 3


def test_topic_family_word_boundary_eliminates_substring_false_positives():
    # "eu" inside "neuroscience" must not trigger governance_policy
    fam, hits = _topic_family({"title": "New neuroscience study on memory", "summary": "Brain plasticity signals"})
    assert fam == "mind_consciousness"
    assert hits >= 1

    # "کار" inside "کاربرد" and "همکاری" must not trigger education_work
    fam_work, hits_work = _topic_family({"title": "همکاری برای کاربرد مدل‌های جدید", "summary": "روش بهینه‌سازی"})
    assert fam_work != "education_work" or hits_work == 0

    # Generic "علوم" alone must not trigger mind_consciousness
    fam_sci, hits_sci = _topic_family({"title": "پیشرفت در علوم مواد", "summary": "تحقیقات جدید شیمی"})
    assert fam_sci != "mind_consciousness" or hits_sci == 0

    # Generic "محاسبات" alone must not collide across quantum and chips_infrastructure
    fam_q, _ = _topic_family({"title": "گزارش درباره محاسبات ابری", "summary": "کاهش هزینه پردازش"})
    assert fam_q != "quantum"


def test_normalized_headline_stem_catches_persian_copula_variants():
    h1 = "نیک بستروم: توقف توسعه هوش مصنوعی با هزینه‌ای همراه است"
    h2 = "نیک بستروم: توقف توسعه هوش مصنوعی با هزینه‌ای همراه خواهد بود"
    assert normalized_headline_stem(h1) == normalized_headline_stem(h2)

    kept, blocked = filter_topic_repetition(
        [{"title": h2, "summary": "بازنشر همان هشدار درباره توقف توسعه هوش مصنوعی."}],
        [{"title": h1, "summary": "هشدار قبلی درباره هزینه توقف توسعه هوش مصنوعی."}],
    )
    assert blocked == 1
    assert kept == []


def test_editorial_naturalness_catches_observed_missing_zwnj_forms():
    issues = persian_editorial_naturalness_issues(
        "گزارش جدید",
        "این سیستم با هزینهای بالا روی مدلهای بزرگ اجرا می‌شود.",
        "فناوریهای جدید به ارزیابی دقیق‌تر سیستمهای هوشمند کمک می‌کنند.",
    )
    assert any(code.startswith("orthographic_form:") for code in issues)
