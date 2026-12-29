"""Deterministic quality gates for source-grounded educational lessons."""
from __future__ import annotations

import re
from typing import Any

from src.education_source_policy import validate_current_sources

# Common Persian transliterations that must never survive the final education draft.
BANNED_TRANSLITERATIONS = {
    "پلی‌کریسیس", "پلی کریسیس", "پلی‌تونی‌تی", "پلی تونی تی",
    "دمیس هاسابیس", "جفری هینتون", "یوئن یوئن آنگ", "یوئن یوئن انگ",
    "سم آلتمن", "یان لوکان", "یان لکون", "ایلیا سوتسکور",
}

REQUIRED_FIELDS = (
    "term_a_definition", "term_a_simple", "term_b_definition", "term_b_simple",
    "technical_explanation", "relationship", "common_misconception", "example", "takeaway",
)

# Differentiated minimum substance floors (characters) per pedagogical role.
FIELD_MIN_LENGTHS: dict[str, int] = {
    "term_a_definition": 65,
    "term_a_simple": 45,
    "term_b_definition": 65,
    "term_b_simple": 45,
    "technical_explanation": 70,
    "relationship": 55,
    "common_misconception": 45,
    "example": 60,
    "takeaway": 45,
}

# Pairs of fields whose pedagogical roles must remain strictly distinct.
NON_OVERLAP_PAIRS: tuple[tuple[str, str], ...] = (
    ("term_a_definition", "term_a_simple"),
    ("term_b_definition", "term_b_simple"),
    ("term_a_definition", "technical_explanation"),
    ("term_b_definition", "technical_explanation"),
    ("term_a_definition", "term_b_definition"),
    ("relationship", "takeaway"),
)

# Generic filler / copy-paste fallback phrases that indicate hollow pedagogy.
BOILERPLATE_PHRASES: tuple[str, ...] = (
    "را می‌توان به‌صورت ساده این‌گونه دید",
    "سازوکار فنی درس از ترکیب دو تعریف پایه",
    "بخش نخست مسئله را پوشش دهد",
    "در سوی دیگر",
    "رابطه پایه درس نشان می‌دهد مرز دقیق آن‌ها باید حفظ شود",
    "مرزبندی دقیق آن‌ها باعث می‌شود معماری، اجرا و ارزیابی با هم اشتباه نشوند",
)

_STOPWORDS = frozenset({
    "و", "در", "به", "از", "که", "را", "این", "آن", "با", "برای", "یک", "است",
    "هست", "شد", "شود", "می", "نمی", "تا", "یا", "اما", "هم", "اگر", "چون",
    "بر", "روی", "زیر", "بین", "پس", "پیش", "نیز", "خود", "آن‌ها", "آنها",
    "این‌ها", "اینها", "هر", "همه", "باید", "تواند", "کنند", "کند", "دهند",
    "دهد", "دارد", "دارند", "شوند", "بود", "بودند", "نيز", "است.",
    "the", "and", "for", "with", "that", "this", "from", "are", "is", "of", "to", "in", "a", "an",
})

_TOKEN_RE = re.compile(r"[\u0600-\u06FF\u200C]+|[A-Za-z][A-Za-z0-9\-]*")
_SENTENCE_SPLIT_RE = re.compile(r"[.؟!؛\n]+")


def _normalize_for_compare(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def _content_tokens(text: str, excluded: frozenset[str] = frozenset()) -> set[str]:
    tokens: set[str] = set()
    for match in _TOKEN_RE.findall(_normalize_for_compare(text)):
        token = match.strip("\u200c-")
        if len(token) < 2 or token in _STOPWORDS or token in excluded:
            continue
        tokens.add(token)
    return tokens


def _term_stopwords(item: dict[str, Any]) -> frozenset[str]:
    raw_terms = " ".join(
        str(item.get(k, "") or "")
        for k in ("education_term_a", "education_term_a_fa", "education_term_b", "education_term_b_fa")
    )
    return frozenset(_content_tokens(raw_terms))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def detect_boilerplate(item: dict[str, Any]) -> list[str]:
    """Detect hollow template phrases that add no pedagogical value."""
    issues: list[str] = []
    for field in REQUIRED_FIELDS:
        text = str(item.get(field, "") or "")
        if any(phrase in text for phrase in BOILERPLATE_PHRASES):
            issues.append(f"boilerplate:{field}")
    return issues


def detect_section_repetition(
    item: dict[str, Any],
    *,
    jaccard_threshold: float = 0.62,
    verbatim_min_chars: int = 40,
) -> list[str]:
    """Detect verbatim reuse or excessive lexical overlap between lesson sections."""
    issues: list[str] = []
    excluded = _term_stopwords(item)

    for left, right in NON_OVERLAP_PAIRS:
        left_raw = _normalize_for_compare(str(item.get(left, "") or ""))
        right_raw = _normalize_for_compare(str(item.get(right, "") or ""))
        if not left_raw or not right_raw:
            continue

        # 1. Verbatim copied clause/sentence detection
        verbatim_hit = False
        for seg in _SENTENCE_SPLIT_RE.split(left_raw):
            clause = seg.strip()
            if len(clause) >= verbatim_min_chars and clause in right_raw:
                issues.append(f"verbatim_repeat:{left}:{right}")
                verbatim_hit = True
                break
        if verbatim_hit:
            continue

        # 2. Content-word Jaccard overlap (skip tiny fragments)
        tokens_l = _content_tokens(left_raw, excluded=excluded)
        tokens_r = _content_tokens(right_raw, excluded=excluded)
        if len(tokens_l) >= 6 and len(tokens_r) >= 6:
            sim = _jaccard(tokens_l, tokens_r)
            if sim >= jaccard_threshold:
                issues.append(f"repetitive:{left}:{right}")

    return issues


def source_quality(source: dict[str, Any]) -> int:
    """Return authority score supplied by the shared source-governance policy."""
    try:
        return int(source.get("authority_score", 0))
    except (TypeError, ValueError):
        return 0


def validate_sources(sources: list[dict[str, Any]]) -> tuple[bool, list[dict[str, Any]], str]:
    """Require two current, independently attributable sources with authority support."""
    return validate_current_sources(sources)


def terminology_errors(item: dict[str, Any]) -> list[str]:
    text = " ".join(str(item.get(k, "")) for k in REQUIRED_FIELDS)
    errors = [x for x in BANNED_TRANSLITERATIONS if x in text]
    phonetic_patterns = ("کدنویسی وایب", "وایب کدینگ", "لوپ انجینیرینگ", "مهندسی کانتکست")
    errors.extend(x for x in phonetic_patterns if x in text)
    return sorted(set(errors))


def educational_quality_score(item: dict[str, Any], sources: list[dict[str, Any]]) -> tuple[int, list[str]]:
    issues: list[str] = []
    for field in REQUIRED_FIELDS:
        if not str(item.get(field, "")).strip():
            issues.append(f"missing:{field}")
    for field in REQUIRED_FIELDS:
        text = str(item.get(field, "")).strip()
        min_len = FIELD_MIN_LENGTHS.get(field, 40)
        if text and len(text) < min_len:
            issues.append(f"too_short:{field}")
    if terminology_errors(item):
        issues.append("terminology")
    issues.extend(detect_boilerplate(item))
    issues.extend(detect_section_repetition(item))
    if not str(item.get("example", "")).strip():
        issues.append("no_example")
    if not str(item.get("relationship", "")).strip():
        issues.append("no_relationship")
    source_ok, _, reason = validate_sources(sources)
    if not source_ok:
        issues.append(f"source:{reason}")

    score = 100
    score -= min(60, len([x for x in issues if x.startswith("missing:") or x.startswith("too_short:")]) * 8)
    if "terminology" in issues:
        score -= 15
    score -= min(30, len([x for x in issues if x.startswith("boilerplate:")]) * 10)
    score -= min(40, len([x for x in issues if x.startswith("repetitive:") or x.startswith("verbatim_repeat:")]) * 15)
    if any(x.startswith("source:") for x in issues):
        score -= 25
    return max(0, score), issues


def assert_publishable(item: dict[str, Any], sources: list[dict[str, Any]], minimum_score: int = 85) -> list[dict[str, Any]]:
    score, issues = educational_quality_score(item, sources)
    if issues or score < minimum_score:
        raise RuntimeError(f"[Education QA] REJECT score={score} issues={','.join(issues) or 'none'}")
    ok, verified, reason = validate_sources(sources)
    if not ok:
        raise RuntimeError(f"[Education Source QA] REJECT {reason}")
    return verified
