import unittest
from pathlib import Path

from src.educational_telegram_style import (
    MAX_DEFINITION,
    MAX_EXAMPLE,
    MAX_MESSAGE,
    MAX_RELATION,
    MAX_SIMPLE,
    MAX_TAKEAWAY,
    format_educational_post,
)
from src.summarize import _DRAFT_REPAIR_PROMPT, _PROMPT

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


class ExpandedSectionBudgetTests(unittest.TestCase):
    def test_news_prompt_requests_expanded_summary_and_why(self):
        self.assertIn("summary باید 3 تا 5 جمله کامل", _PROMPT)
        self.assertIn("why_it_matters باید 3 تا 4 جمله کامل و معمولاً 320 تا 500 نویسه", _PROMPT)
        self.assertIn("summary باید 3 تا 5 جمله کامل", _DRAFT_REPAIR_PROMPT)
        self.assertIn("why_it_matters باید 3 تا 4 جمله کامل و معمولاً 320 تا 500 نویسه", _DRAFT_REPAIR_PROMPT)

    def test_only_educational_concept_budgets_are_expanded(self):
        self.assertEqual(MAX_DEFINITION, 650)
        self.assertEqual(MAX_SIMPLE, 380)
        self.assertEqual(MAX_RELATION, 360)
        self.assertEqual(MAX_EXAMPLE, 380)
        self.assertEqual(MAX_TAKEAWAY, 240)

    def test_education_renderer_matches_canonical_telegram_safe_limit(self):
        self.assertEqual(MAX_MESSAGE, 3900)

    def test_education_still_fails_closed_above_single_message_budget(self):
        sources = [
            {"name": "NIST", "url": "https://www.nist.gov/", "year": 2026,
             "current_verified": True, "current_status": "maintained_current",
             "organization": "nist", "authority_tier": 1, "authority_score": 95},
            {"name": "Stanford", "url": "https://hai.stanford.edu/", "year": 2026,
             "current_verified": True, "current_status": "dated_current",
             "organization": "stanford", "authority_tier": 1, "authority_score": 95},
        ]
        item = {
            "education_number": 1,
            "education_term_a": "Artificial Intelligence (AI)",
            "education_term_a_fa": "هوش مصنوعی",
            "education_term_b": "Machine Learning (ML)",
            "education_term_b_fa": "یادگیری ماشین",
            "term_a_definition": "هوش مصنوعی حوزه مهندسی ساخت سامانه‌هایی است که ادراک، استدلال، پیش‌بینی و تصمیم‌گیری هدفمند انجام می‌دهند.",
            "term_a_simple": "به زبان روزمره، سامانه‌ای است که مسئله را تحلیل می‌کند و خروجی معنادار و قابل استفاده تولید می‌کند.",
            "term_b_definition": "یادگیری ماشین زیرشاخه‌ای است که به کمک داده و تجربه آماری، الگوها و قواعد را بدون برنامه‌نویسی صریح می‌آموزد.",
            "term_b_simple": "به‌جای نوشتن همه شروط به‌صورت دستی، نمونه‌های واقعی نشان می‌دهیم تا الگوی پنهان استخراج شود.",
            "technical_explanation": "در فرایند آموزش، پارامترهای شبکه با بهینه‌سازی تابع زیان روی نمایش‌های عددی داده به‌روزرسانی می‌شوند تا خطای پیش‌بینی کم شود.",
            "common_misconception": "هر سامانه هوشمند الزاماً مبتنی بر یادگیری ماشین نیست؛ موتورهای قاعده‌محور نیز در دامنه گسترده هوش مصنوعی قرار می‌گیرند.",
            "relationship": "یادگیری ماشین یکی از ابزارهای کلیدی درون زیست‌بوم بزرگ‌تر هوش مصنوعی برای حل مسائل مبتنی بر داده است.",
            "example": "فیلتر تشخیص هرزنامه با بررسی هزاران پیام برچسب‌خورده، الگوهای مشکوک را می‌شناسد و ایمیل‌های تازه را دسته‌بندی می‌کند.",
            "takeaway": "پیش از انتخاب فناوری، بررسی کن مسئله با منطق صریح حل می‌شود یا نیازمند یادگیری الگو از داده است.",
            "education_sources": sources,
        }
        text = format_educational_post(item)
        self.assertLessEqual(len(text), MAX_MESSAGE)


if __name__ == "__main__":
    unittest.main()
