"""Regression tests for Phase 8 Education pedagogy rewrite."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from src.education_quality import (
    detect_boilerplate,
    detect_section_repetition,
    educational_quality_score,
)
from src.educational_content import load_curriculum
from src.educational_telegram_style import MAX_MESSAGE, format_educational_post

ROOT = Path(__file__).resolve().parents[1]
RECOVERY_PATH = ROOT / "scripts" / "education_recovery.py"

spec = importlib.util.spec_from_file_location("education_recovery_phase8", RECOVERY_PATH)
recovery_mod = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(recovery_mod)


def _sample_sources() -> list[dict]:
    return [
        {
            "name": "NIST AI RMF",
            "url": "https://www.nist.gov/itl/ai-risk-management-framework",
            "year": 2026,
            "current_verified": True,
            "current_status": "maintained_current",
            "organization": "nist",
            "authority_tier": 1,
            "authority_score": 95,
        },
        {
            "name": "Stanford AI Index 2026",
            "url": "https://hai.stanford.edu/ai-index/2026-ai-index-report",
            "year": 2026,
            "current_verified": True,
            "current_status": "dated_current",
            "organization": "stanford",
            "authority_tier": 1,
            "authority_score": 95,
        },
    ]


def test_detect_section_repetition_catches_verbatim_seed_copy():
    seed = "حوزه علمی و مهندسی ساخت سامانه‌هایی برای ادراک، استدلال، یادگیری و پیش‌بینی هدفمند."
    item = {
        "education_term_a": "Artificial Intelligence",
        "education_term_a_fa": "هوش مصنوعی",
        "education_term_b": "Machine Learning",
        "education_term_b_fa": "یادگیری ماشین",
        "term_a_definition": seed,
        "term_a_simple": f"به بیان ساده: {seed}",
        "term_b_definition": "زیرحوزه‌ای از هوش مصنوعی که از داده برای آموختن الگوها و تنظیم وزن مدل استفاده می‌کند.",
        "term_b_simple": "به جای نوشتن دستی همه قوانین، نمونه‌های واقعی را به مدل می‌دهیم تا الگو را استخراج کند.",
        "technical_explanation": f"سازوکار فنی شامل این تعریف است: {seed}",
        "relationship": "یادگیری ماشین یکی از روش‌های پیاده‌سازی هوش مصنوعی است و همه سامانه‌های هوشمند یادگیری ماشین نیستند.",
        "common_misconception": "این دو مفهوم دقیقاً یکی نیستند و سامانه‌های قاعده‌محور نیز زیرمجموعه هوش مصنوعی به شمار می‌آیند.",
        "example": "یک فیلتر هرزنامه با دیدن هزاران پیام برچسب‌خورده، الگوهای پیام ناخواسته را شناسایی و دسته‌بندی می‌کند.",
        "takeaway": "پیش از انتخاب فناوری، روشن کن مسئله با قاعده صریح حل می‌شود یا نیازمند یادگیری از داده است.",
    }
    issues = detect_section_repetition(item)
    assert "verbatim_repeat:term_a_definition:term_a_simple" in issues
    assert "verbatim_repeat:term_a_definition:technical_explanation" in issues


def test_detect_boilerplate_catches_old_fallback_phrases():
    item = {
        "term_a_definition": "تعریف علمی مفهوم اول برای تست.",
        "term_a_simple": "هوش مصنوعی را می‌توان به‌صورت ساده این‌گونه دید: تعریف قبلی.",
        "term_b_definition": "تعریف علمی مفهوم دوم برای تست.",
        "term_b_simple": "توضیح متفاوت برای مفهوم دوم.",
        "technical_explanation": "سازوکار فنی درس از ترکیب دو تعریف پایه به دست می‌آید.",
        "relationship": "رابطه میان این دو مفهوم در مهندسی مهم است.",
        "common_misconception": "برداشت نادرست این است که این دو مترادف‌اند.",
        "example": "در یک سامانه، مفهوم اول بخش نخست مسئله را پوشش دهد.",
        "takeaway": "نکته کلیدی این درس مرزبندی دقیق این دو مفهوم است.",
    }
    issues = detect_boilerplate(item)
    assert "boilerplate:term_a_simple" in issues
    assert "boilerplate:technical_explanation" in issues
    assert "boilerplate:example" in issues


def test_quality_score_rejects_short_hollow_sections():
    item = {
        "term_a_definition": "کوتاه است.",
        "term_a_simple": "خیلی کوتاه.",
        "term_b_definition": "تعریف علمی دوم هم بیش از اندازه کوتاه است.",
        "term_b_simple": "توضیح دوم کوتاه.",
        "technical_explanation": "توضیح فنی ناکافی.",
        "relationship": "مربوط به هم.",
        "common_misconception": "غلط است.",
        "example": "مثال ساده.",
        "takeaway": "نکته کوتاه.",
    }
    score, issues = educational_quality_score(item, _sample_sources())
    assert score < 85
    assert "too_short:term_a_definition" in issues
    assert "too_short:technical_explanation" in issues


def test_rewritten_deterministic_fallback_passes_qa_and_renders_cleanly_for_lessons_1_to_4():
    lessons = load_curriculum()["education"]["lessons"][:4]
    sources = _sample_sources()
    for lesson in lessons:
        item = recovery_mod._deterministic_education_item(lesson, sources)
        item["education_number"] = int(lesson["id"])
        score, issues = educational_quality_score(item, sources)
        assert issues == [], f"Lesson {lesson['id']} had QA issues: {issues}"
        assert score == 100
        # Ensure seed text is not repeated verbatim inside simple or technical_explanation
        assert lesson["a"]["seed"].strip() not in item["term_a_simple"]
        assert lesson["b"]["seed"].strip() not in item["term_b_simple"]
        assert lesson["a"]["seed"].strip() not in item["technical_explanation"]
        assert lesson["b"]["seed"].strip() not in item["technical_explanation"]
        rendered = format_educational_post(item)
        assert len(rendered) <= MAX_MESSAGE
        # New cleaner layout should not spam 6+ short dividers
        assert rendered.count("──────────────") <= 2
