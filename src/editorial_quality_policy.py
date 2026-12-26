"""Single source of truth for production editorial quality gates."""
from __future__ import annotations

import re

TITLE_PERSIAN_RATIO_MIN = 0.25
BODY_PERSIAN_RATIO_MIN = 0.60
SUMMARY_MIN_CHARS = 180
WHY_MIN_CHARS = 140
SHORT_SOURCE_SUMMARY_MIN_CHARS = 120
SHORT_SOURCE_WHY_MIN_CHARS = 100
# Editorial quality is enforced by language, evidence, specificity and value gates.
# The ranking score is a prioritization signal, not a stale-state publication floor.
NORMAL_SCORE_TOLERANCE = 10.0
NORMAL_SCORE_FLOOR = 55.0
# Protected Tier-0 stories are allowed to bypass the normal publication quota,
# but never the minimum editorial quality floor. This prevents watchlist metadata
# from becoming a second path around quality-ranked publication.
PROTECTED_SCORE_FLOOR = 55.0
TITLE_MAX_CHARS = 160
LATIN_TOKEN_MAX_CHARS = 64
# Reject accidental Latin fragments embedded inside Persian words, such as
# "قابلAttentionی". Official product/model names remain allowed when separated.
_EMBEDDED_LATIN_RE = re.compile(r"[\u0600-\u06FF][A-Za-z]{4,}[\u0600-\u06FF]")
# Reject accidental non-Persian/non-Latin script leakage (e.g., Hangul "ر이터ز",
# CJK, Japanese kana, Cyrillic, Thai, or Devanagari) emitted by multilingual LLMs.
_DISALLOWED_FOREIGN_SCRIPT_RE = re.compile(
    r"[\uAC00-\uD7AF\u1100-\u11FF\u3130-\u318F"
    r"\u4E00-\u9FFF\u3400-\u4DBF"
    r"\u3040-\u30FF"
    r"\u0400-\u04FF"
    r"\u0E00-\u0E7F"
    r"\u0900-\u097F]"
)
_MISTRANSLATED_SCIENTIFIC_UNITS = (
    "شتاب یک گرامی",
    "شتاب ۱ گرامی",
    "شتاب 1 گرامی",
)
_BIDI_CONTROLS = "\u202A\u202B\u202C\u202D\u202E\u2066\u2067\u2069\u200E\u200F"
_LTR_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9._+/#:&'’()\-]*")
_URL_RE = re.compile(r"https?://[^\s<>\"]+")
_GENERIC_WHY = (
    "این خبر نشان می‌دهد",
    "این موضوع نشان می‌دهد",
    "این پیشرفت می‌تواند",
    "این فناوری می‌تواند",
    "اهمیت این خبر در این است",
    "در آینده می‌تواند",
    "می‌تواند آینده هوش مصنوعی را تغییر دهد",
    "گامی مهم در مسیر",
    "اهمیت زیادی دارد",
)
_IMPACT_MARKERS = (
    "باعث", "منجر", "امکان", "کاهش", "افزایش", "بهبود", "تغییر", "پیامد", "ریسک",
    "هزینه", "دقت", "سرعت", "کاربرد", "استقرار", "ارزیابی", "محدودیت", "مزیت",
    "اثر", "رقابت", "بازار", "پژوهش", "سیاست", "حکمرانی",
)
_SPECIFICITY_MARKERS = (
    "مدل", "روش", "آزمایش", "نتیجه", "داده", "معماری", "عامل", "آموزش", "استنتاج",
    "ارزیابی", "معیار", "پژوهش", "مقاله", "سیستم", "کد", "ربات", "کوانتوم", "ژنوم",
    "پروتئین", "آگاهی", "شناخت", "AGI", "LLM", "AI", "RL", "SFT", "DPO", "RAG",
)
_GENERIC_WORDS = {"این", "آن", "برای", "در", "از", "به", "با", "که", "و", "یک", "است", "شود", "دارد", "همین", "موضوع", "خبر", "فناوری", "پژوهش"}


_TRANSLATIONESE_PATTERNS = (
    "گزارش می‌کند که",
    "در یک حرکت",
    "به منظور انجام",
    "می‌باشد",
    "می‌گردد",
    "صورت می‌گیرد",
    "این موضوع در حال حاضر",
    "برای انجام این کار",
    "در این راستا",
    "لازم به ذکر است",
)

# Common orthographic failures observed in production output. The list is
# intentionally conservative: it targets missing ZWNJ/spacing in forms that
# materially degrade professional Persian without rejecting ordinary words.
_PERSIAN_ORTHOGRAPHIC_BAD_FORMS = (
    "شبکههای", "دادههای", "تحلیلهای", "تفاوتهای", "پروتئینهای",
    "سلسلهمراتب", "چهطور", "ردهپوش", "میجاسوسد",
    "هزینهای", "فناوریهای", "پروژههای", "برنامههای", "مدلهای", "سیستمهای",
)
_PERSIAN_JOINED_VERBS = re.compile(
    r"\bمی(?:تواند|توانند|شود|شوند|کند|کنند|دهد|دهند|گیرد|گیرند|رسد|رسند|رود|روند|"
    r"ماند|مانند|سازد|سازند|گذارد|گذارند|گیرد|گیرند|گوید|گویند)\b"
    r"|\bنمی(?:تواند|توانند|شود|شوند|کند|کنند|دهد|دهند|گیرد|گیرند|رسد|رسند|رود|روند|"
    r"ماند|مانند|سازد|سازند|گذارد|گذارند|گوید|گویند)\b"
)

def persian_editorial_naturalness_issues(title: str, summary: str, why_it_matters: str) -> list[str]:
    """Return stable reason codes for the bounded Persian fluency contract."""
    fields = [str(title or "").strip(), str(summary or "").strip(), str(why_it_matters or "").strip()]
    body = " ".join(fields[1:])
    if not all(fields):
        return ["missing_editorial_field"]

    issues: list[str] = []
    combined = " ".join(fields)
    if has_disallowed_foreign_script(combined):
        issues.append("disallowed_foreign_script")
    bad_units = [unit for unit in _MISTRANSLATED_SCIENTIFIC_UNITS if unit in combined]
    if bad_units:
        issues.append("mistranslated_scientific_unit:" + "|".join(bad_units[:2]))
    translationese = [pattern for pattern in _TRANSLATIONESE_PATTERNS if pattern in body]
    if sum(body.count(pattern) for pattern in _TRANSLATIONESE_PATTERNS) >= 2:
        issues.append("repeated_translationese:" + "|".join(translationese[:4]))

    bad_forms = [form for form in _PERSIAN_ORTHOGRAPHIC_BAD_FORMS if form in body]
    if bad_forms:
        issues.append("orthographic_form:" + "|".join(bad_forms[:4]))

    # Inspect the original text here: correct ZWNJ forms such as «می‌کند» must
    # remain distinguishable from the incorrect «میکند».
    joined_verbs = _PERSIAN_JOINED_VERBS.findall(body)
    if joined_verbs:
        issues.append("joined_verb_without_zwnj:" + "|".join(dict.fromkeys(joined_verbs[:4])))

    sentences = [s.strip() for s in re.split(r"(?<=[.!؟])\s+", body) if s.strip()]
    # Conjunctions such as «، اما این نتیجه» are ordinary Persian. Do not
    # reject prose based on the first letter of the following word; the
    # orthography, translationese, joined-verb and sentence-length checks above
    # are the bounded deterministic naturalness contract.
    long_sentences = [len(sentence) for sentence in sentences if len(sentence) > 240]
    if len(sentences) >= 3 and len(long_sentences) >= 2:
        issues.append(f"multiple_overlong_sentences:{len(long_sentences)}")
    return issues


def persian_editorial_naturalness_ok(title: str, summary: str, why_it_matters: str) -> bool:
    """Return whether the Persian prose passes the deterministic naturalness contract."""
    return not persian_editorial_naturalness_issues(title, summary, why_it_matters)

def persian_ratio(text: str) -> float:
    letters = re.findall(r"[A-Za-z\u0600-\u06FF]", text or "")
    if not letters:
        return 0.0
    return sum("\u0600" <= c <= "\u06FF" for c in letters) / len(letters)


def news_language_ok(title: str, summary: str, why_it_matters: str) -> bool:
    return (
        persian_ratio(title) >= TITLE_PERSIAN_RATIO_MIN
        and persian_ratio(summary) >= BODY_PERSIAN_RATIO_MIN
        and persian_ratio(why_it_matters) >= BODY_PERSIAN_RATIO_MIN
    )


def length_ok(summary: str, why_it_matters: str, source_text: str) -> bool:
    source_len = len((source_text or "").strip())
    summary_len = len((summary or "").strip())
    why_len = len((why_it_matters or "").strip())
    if source_len < 350:
        return summary_len >= SHORT_SOURCE_SUMMARY_MIN_CHARS and why_len >= SHORT_SOURCE_WHY_MIN_CHARS
    return summary_len >= SUMMARY_MIN_CHARS and why_len >= WHY_MIN_CHARS


def _sentence_count(text: str) -> int:
    parts = [p.strip() for p in re.split(r"(?<=[.!؟])\s+", str(text or "")) if p.strip()]
    return len(parts)


def _content_tokens(text: str) -> set[str]:
    value = str(text or "").lower()
    latin = {x for x in re.findall(r"[a-z][a-z0-9.+/#-]{1,}", value) if len(x) >= 2}
    persian = {x for x in re.findall(r"[\u0600-\u06ff]{3,}", value) if x not in _GENERIC_WORDS}
    return latin | persian


def _specificity_score(summary: str) -> int:
    value = str(summary or "")
    score = 0
    if re.search(r"\d", value):
        score += 1
    if re.search(r"\b[A-Z][A-Za-z0-9.+/#-]{1,}\b", value):
        score += 1
    lower = value.lower()
    score += min(2, sum(1 for marker in _SPECIFICITY_MARKERS if marker.lower() in lower))
    if re.search(r"(?:در|با|روی|برای)\s+[\u0600-\u06ffA-Za-z]", value):
        score += 1
    return score


def _overlap(a: str, b: str) -> float:
    left, right = _content_tokens(a), _content_tokens(b)
    if not left or not right:
        return 0.0
    return len(left & right) / max(1, len(left | right))


def _source_support(summary: str, why: str, source_text: str) -> tuple[float, float]:
    """Measure source evidence without treating cross-language translation as missing evidence."""
    source = _content_tokens(source_text)
    summary_tokens = _content_tokens(summary)
    why_tokens = _content_tokens(why)
    if not source:
        return 0.0, 0.0
    lexical_summary = len(summary_tokens & source) / max(1, len(summary_tokens))
    lexical_why = len(why_tokens & source) / max(1, len(why_tokens))
    source_anchors = set(re.findall(r"\d+(?:[.,]\d+)?%?", source_text or ""))
    source_anchors |= {x.lower() for x in re.findall(r"\b[A-Z][A-Za-z0-9.+/#-]{1,}\b", source_text or "") if len(x) >= 2}
    if source_anchors and persian_ratio(summary) >= BODY_PERSIAN_RATIO_MIN:
        def anchor_ratio(text: str) -> float:
            text_value = str(text or "")
            present = set(re.findall(r"\d+(?:[.,]\d+)?%?", text_value))
            present |= {x.lower() for x in re.findall(r"\b[A-Z][A-Za-z0-9.+/#-]{1,}\b", text_value) if len(x) >= 2}
            return len(present & source_anchors) / max(1, len(present))
        anchor_summary = anchor_ratio(summary)
        anchor_why = anchor_ratio(why)
        source_is_mostly_latin = persian_ratio(source_text) < 0.35
        if source_is_mostly_latin:
            summary_support = max(lexical_summary, anchor_summary * 0.55)
            derived_why = _overlap(why, summary) * 0.50 if summary_support >= 0.12 else 0.0
            return summary_support, max(lexical_why, anchor_why * 0.35, derived_why)
    return lexical_summary, lexical_why


def editorial_sections_redundant(summary: str, why_it_matters: str) -> bool:
    """Whether the two editorial blocks mostly restate the same information."""
    why_text = str(why_it_matters or "").strip()
    # Generic impact boilerplate must never become acceptable merely because
    # it shares broad AI/future vocabulary with the summary.
    if any(phrase in why_text for phrase in _GENERIC_WHY):
        return False
    left = _content_tokens(summary)
    right = _content_tokens(why_it_matters)
    if not left or not right:
        return False
    shared = len(left & right)
    containment = shared / max(1, min(len(left), len(right)))
    return containment >= 0.62 or _overlap(summary, why_it_matters) >= 0.48


def editorial_value_ok(title: str, summary: str, why_it_matters: str, source_text: str = "") -> bool:
    """Reject fluent-but-empty News copy while requiring evidence from the supplied source."""
    summary = str(summary or "").strip()
    why = str(why_it_matters or "").strip()
    source = str(source_text or "").strip()
    source_len = len(source)
    if not summary or not why:
        return False
    if source_len >= 350 and _sentence_count(summary) < 2:
        return False
    sections_redundant = editorial_sections_redundant(summary, why)
    if source_len >= 350 and _sentence_count(why) < 2 and not sections_redundant:
        return False
    if _specificity_score(summary) < 3:
        return False
    if not sections_redundant:
        if any(phrase in why for phrase in _GENERIC_WHY):
            return False
        if not any(marker in why for marker in _IMPACT_MARKERS):
            return False
    if len(summary) > 260 and len(summary) / max(1, source_len) < 0.06 and source_len >= 700:
        return False
    summary_support, why_support = _source_support(summary, why, source)
    if source_len >= 350:
        if persian_ratio(summary) >= BODY_PERSIAN_RATIO_MIN and persian_ratio(source) < 0.35:
            if summary_support < 0.12 or (why_support < 0.04 and not sections_redundant):
                return False
        elif summary_support < 0.28 or (why_support < 0.16 and not sections_redundant):
            return False
    elif source_len > 0:
        if persian_ratio(summary) >= BODY_PERSIAN_RATIO_MIN and persian_ratio(source) < 0.35:
            if summary_support < 0.08 or (why_support < 0.03 and not sections_redundant):
                return False
        elif summary_support < 0.20 or (why_support < 0.10 and not sections_redundant):
            return False
    return True


def headline_quality_ok(title: str) -> bool:
    value = str(title or "").strip()
    if not value or len(value) > TITLE_MAX_CHARS:
        return False
    if value.endswith(("...", "…", "!!!", "؟؟؟")):
        return False
    if re.search(r"\b(?:BREAKING|SHOCKING|MUST SEE|WOW)\b", value, re.I):
        return False
    return not re.search(r"(.)\1\1\1", value)


def has_disallowed_foreign_script(text: str) -> bool:
    """Return True when text contains unexpected Hangul/CJK/kana/Cyrillic/Thai/Devanagari characters."""
    return bool(_DISALLOWED_FOREIGN_SCRIPT_RE.search(str(text or "")))


def has_mistranslated_scientific_unit(text: str) -> bool:
    """Return True when text contains a known catastrophic scientific-unit mistranslation."""
    value = str(text or "")
    return any(unit in value for unit in _MISTRANSLATED_SCIENTIFIC_UNITS)


def terminology_safety_ok(text: str) -> bool:
    value = str(text or "")
    if any(ch in value for ch in _BIDI_CONTROLS):
        return False
    if has_disallowed_foreign_script(value):
        return False
    if has_mistranslated_scientific_unit(value):
        return False
    if _EMBEDDED_LATIN_RE.search(value):
        return False
    return all(not (len(token) > LATIN_TOKEN_MAX_CHARS and not _URL_RE.match(token)) for token in _LTR_TOKEN_RE.findall(value))


def editorial_fields_ok(title: str, summary: str, why_it_matters: str) -> bool:
    return headline_quality_ok(title) and terminology_safety_ok(title) and terminology_safety_ok(summary) and terminology_safety_ok(why_it_matters)


def normal_score_allowed(score: float, previous_score: float | None) -> bool:
    """Use ranking score only as a bounded minimum-quality signal.

    Previous published scores are retained for diagnostics and analytics, but are
    deliberately not used as a hard publication baseline. The previous policy
    could permanently suppress the entire normal-news portfolio when score scale
    or ranking weights changed between deployments.
    """
    try:
        value = float(score)
    except (TypeError, ValueError):
        return False
    return value >= NORMAL_SCORE_FLOOR


def protected_score_allowed(score: float) -> bool:
    """Allow Protected/Tier-0 only when it independently clears the quality floor.

    Protected status exempts a substantive interview from the normal-news quota,
    not from minimum quality. This prevents leader-watch metadata from overriding
    the same objective floor applied to ordinary news.
    """
    try:
        value = float(score)
    except (TypeError, ValueError):
        return False
    return value >= PROTECTED_SCORE_FLOOR
