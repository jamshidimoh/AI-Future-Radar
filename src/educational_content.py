"""Source-grounded Persian educational content for AI Future Tech Radar."""
from __future__ import annotations

import html
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import requests
import yaml

from src.education_dynamic_sources import dynamic_source_candidates, rank_verified_sources
from src.education_editor import normalize_education_item, terminology_review_prompt
from src.education_quality import educational_quality_score
from src.education_source_policy import MIN_CURRENT_YEAR, assess_source, validate_current_sources
from src.educational_telegram_style import format_educational_post  # noqa: F401
from src.llm_router_light import call_llm_with_fallback, get_quality_chain
from src.state_io import load_json_state

logger = logging.getLogger(__name__)

MIN_SOURCE_YEAR = MIN_CURRENT_YEAR
ROOT = Path(__file__).resolve().parent.parent
CURRICULUM_PATH = ROOT / "config" / "education_curriculum.yaml"
MODULES_PATH = ROOT / "config" / "education_curriculum_modules.yaml"
EMERGING_PATH = ROOT / "config" / "emerging_terminology.yaml"
EXPANSION_PATH = ROOT / "config" / "education_curriculum_expansion.yaml"
SOURCE_FALLBACKS_PATH = ROOT / "config" / "education_source_fallbacks.yaml"
STATE_PATH = ROOT / "data" / "education_state.json"

LESSON_15_CURRENT_SOURCES = [
    {"name": "NIST: Lessons Learned from the Consortium — Tool Use in Agent Systems", "url": "https://www.nist.gov/news-events/news/2025/08/lessons-learned-consortium-tool-use-agent-systems", "year": 2025},
    {"name": "Google Developers: What's new with Agents: ADK, Agent Engine, and A2A Enhancements", "url": "https://developers.googleblog.com/en/agents-adk-agent-engine-a2a-enhancements-google-io/", "year": 2025},
]

def _default_state():
    return {"version": 6, "next_lesson": 1, "next_slot": 0, "completed": [], "updated_at": 0}

def load_state():
    data = load_json_state(STATE_PATH, {}, label="education state")
    if not isinstance(data, dict):
        return _default_state()
    base = _default_state()
    base.update(data)
    base["completed"] = list(base.get("completed") or [])
    return base

def save_state(state):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = int(time.time())
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_PATH)

def _load_yaml_file(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}

def load_curriculum():
    return _load_yaml_file(CURRICULUM_PATH)

def load_curriculum_modules():
    data = _load_yaml_file(MODULES_PATH)
    return data.get("education_curriculum_modules", {})

def load_emerging():
    return _load_yaml_file(EMERGING_PATH)

def load_curriculum_expansion():
    data = _load_yaml_file(EXPANSION_PATH)
    return data.get("education_curriculum_expansion", {})

def load_source_fallbacks() -> dict[str, list[dict[str, Any]]]:
    try:
        mapping = _load_yaml_file(SOURCE_FALLBACKS_PATH).get("education_source_fallbacks") or {}
        return {str(k): list(v or []) for k, v in mapping.items()}
    except (TypeError, ValueError):
        return {}

def _base_lessons():
    return list(load_curriculum().get("education", {}).get("lessons") or []) + list(load_curriculum_modules().get("lessons") or [])

def _emerging_lessons():
    data = load_emerging().get("emerging_terminology", {})
    return list(data.get("lessons") or []) if data.get("enabled", True) else []

def _expansion_lessons():
    data = load_curriculum_expansion()
    return list(data.get("lessons") or []) if data.get("enabled", True) else []

def _lesson_sequence():
    """Build one canonical, ID-ordered course and reject gaps or duplicate lessons."""
    sequence = [("foundation", lesson) for lesson in _base_lessons()]
    sequence.extend(("emerging", lesson) for lesson in _emerging_lessons())
    sequence.extend(("expansion", lesson) for lesson in _expansion_lessons())
    sequence.sort(key=lambda pair: int(pair[1].get("id", 0) or 0))
    ids = [int(lesson.get("id", 0) or 0) for _, lesson in sequence]
    if any(not lesson_id for lesson_id in ids):
        raise RuntimeError("[Education Curriculum] lesson without a valid ID")
    if len(ids) != len(set(ids)):
        raise RuntimeError("[Education Curriculum] duplicate lesson IDs")
    if ids and ids != list(range(1, max(ids) + 1)):
        raise RuntimeError(f"[Education Curriculum] sequence gap or disorder: {ids[:8]}...{ids[-8:]}")
    return sequence

def _completed_ids(state=None):
    state = state or load_state()
    return {int(x) for x in (state.get("completed") or []) if str(x).lstrip("-").isdigit()}

def _next_lesson():
    """Return the first uncompleted lesson in curriculum order; never wrap.

    Exhausted curricula fail closed. State pointers are metadata only and are
    never allowed to select an already-completed lesson.
    """
    sequence = _lesson_sequence()
    if not sequence:
        return None, 0, 0
    completed = _completed_ids()
    for _, lesson in sequence:
        lesson_id = int(lesson.get("id", 0) or 0)
        if lesson_id and lesson_id not in completed:
            return lesson, lesson_id, len(sequence)
    print(f"[Education Selection] curriculum exhausted: total={len(sequence)} completed={len(completed)}; publication blocked", flush=True)
    return None, 0, len(sequence)

def _extract_source_year(raw_html: str) -> int | None:
    structured_patterns = [
        r'"datePublished"\s*:\s*"(20\d{2})[-/]\d{1,2}[-/]\d{1,2}',
        r'"dateModified"\s*:\s*"(20\d{2})[-/]\d{1,2}[-/]\d{1,2}',
        r'"dateCreated"\s*:\s*"(20\d{2})[-/]\d{1,2}[-/]\d{1,2}',
        r'<meta[^>]+(?:property|name)=["\'](?:article:published_time|article:modified_time|citation_date|date|publishdate|last-modified)["\'][^>]+content=["\']([^"\']+)',
    ]
    years = []
    for pattern in structured_patterns:
        for source_match in re.finditer(pattern, raw_html, flags=re.I):
            year_match = re.search(r"20\d{2}", source_match.group(1))
            if year_match:
                years.append(int(year_match.group(0)))
    if years:
        return max(years)
    patterns = [
        r"(?:last\s+updated|updated|modified|reviewed)\s*[:\-]?\s*(20\d{2})[-/]\d{1,2}[-/]\d{1,2}",
        r"(?:published|publication|approved)\s*[:\-]?\s*(20\d{2})[-/]\d{1,2}[-/]\d{1,2}",
        r"(?:published|publication|approved)\s+[^\d]{0,40}(20\d{2})",
        r"/(20\d{2})/\d{1,2}/",
        r"(20\d{2})[-/]\d{1,2}[-/]\d{1,2}",
    ]
    for pattern in patterns:
        date_match = re.search(pattern, raw_html, flags=re.I)
        if date_match:
            return int(date_match.group(1))
    return None

def _fetch_reference(url):
    try:
        r = requests.get(url, timeout=10, headers={"User-Agent": "AI-Future-Tech-Radar/education-source-check"})
        r.raise_for_status()
        if "text/html" not in r.headers.get("content-type", ""):
            print(f"[Education] reference fetch skipped: unsupported content type url={url} content_type={r.headers.get('content-type', '')}", flush=True)
            return "", None
        raw_html = r.text
        year = _extract_source_year(raw_html)
        text = raw_html
        low = text.lower()
        for token in ("<script", "<style", "<nav", "<footer"):
            while token in low:
                start = low.find(token)
                end = low.find("</", start)
                if start < 0 or end < 0:
                    break
                text = text[:start] + text[end:]
                low = text.lower()
        text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()
        if not text:
            print(f"[Education] reference fetch skipped: empty extracted content url={url}", flush=True)
            return "", None
        return text[:5000], year
    except Exception as exc:
        print(f"[Education] reference fetch skipped: {url} | {exc}", flush=True)
        logger.warning("Education reference fetch skipped for %s: %s", url, exc, exc_info=True)
        return "", None

def _parse_json(raw, keys):
    try:
        text = str(raw or "").strip()
        if text.startswith("```"):
            text = "\n".join(text.splitlines()[1:-1]).strip()
        start, end = text.find("{"), text.rfind("}")
        data = json.loads(text[start:end + 1] if start >= 0 and end > start else text)
        return {k: str(data[k]).strip() for k in keys} if isinstance(data, dict) and all(str(data.get(k, "")).strip() for k in keys) else None
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        print(f"[Education] generated JSON invalid: {exc}", flush=True)
        return None

def _source_candidates(lesson: dict[str, Any]) -> list[dict[str, Any]]:
    lesson_id = str(int(lesson.get("id", 0) or 0))
    candidates = list(lesson.get("sources") or [])
    candidates.extend(load_source_fallbacks().get(lesson_id, []))
    if int(lesson.get("id", 0) or 0) == 15:
        candidates.extend(LESSON_15_CURRENT_SOURCES)
    deduped, seen = [], set()
    for source in candidates:
        url = str(source.get("url", "")).strip()
        if not url or url in seen:
            continue
        seen.add(url)
        deduped.append(dict(source))
    return dynamic_source_candidates(lesson, deduped, limit=8)

def _generate(lesson):
    a, b = lesson["a"], lesson["b"]
    status = str(lesson.get("status", "established"))
    sources = _source_candidates(lesson)
    source_blocks, verified_sources = [], []
    for source in sources:
        url = str(source.get("url", "")).strip()
        excerpt, detected_year = _fetch_reference(url)
        if not excerpt:
            print(f"[Education Source Gate] rejected retrieval url={url}", flush=True)
            continue
        declared = source.get("year")
        declared_year = int(declared) if str(declared or "").isdigit() else None
        assessment = assess_source(url=url, reachable=True, detected_year=detected_year, declared_year=declared_year)
        if not assessment.get("current"):
            print(f"[Education Source Gate] rejected status={assessment.get('status')} url={url}", flush=True)
            continue
        verified = {**source, "year": assessment.get("year", detected_year if detected_year is not None else declared_year), "current_verified": True, "current_status": assessment.get("status"), "organization": assessment.get("organization"), "authority_tier": assessment.get("authority_tier"), "authority_score": assessment.get("authority_score")}
        verified_sources.append(verified)
        current_label = str(assessment.get("year") or assessment.get("status") or "current")
        source_blocks.append(f"منبع: {source.get('name')}\nوضعیت زمانی: {current_label}\nURL: {url}\nبخش بازیابی‌شده: {excerpt[:2200]}")
    verified_sources = rank_verified_sources(verified_sources)
    source_ok, verified_sources, source_reason = validate_current_sources(verified_sources)
    if not source_ok:
        print(f"[Education Source Gate] FAILED lesson={lesson.get('id')} reason={source_reason}", flush=True)
        return None, verified_sources
    prompt = """تو معلم ارشد و نویسنده علمی یک کانال میکروآموزش فارسی درباره هوش مصنوعی هستی.
معماری آموزشی بدون تکرار (هر بخش دقیقاً یک نقش آموزشی مستقل دارد — هیچ جمله یا تعریفی را بین بخش‌ها تکرار نکن):
- term_a_definition (۲ جمله دقیق، ۹۰ تا ۱۸۰ کاراکتر): تعریف علمی مفهوم اول با بیان ویژگی تعیین‌کننده و مرز آن بر پایه منابع داده‌شده.
- term_a_simple (۱ تا ۲ جمله شهودی، ۶۰ تا ۱۴۰ کاراکتر): تشبیه روزمره یا تصویر ذهنی قابل‌لمس برای مفهوم اول؛ کپی یا بازنویسی لفظ‌به‌لفظ تعریف علمی ممنوع.
- term_b_definition (۲ جمله دقیق، ۹۰ تا ۱۸۰ کاراکتر): تعریف علمی مفهوم دوم با تمرکز بر تمایز آن از مفهوم اول.
- term_b_simple (۱ تا ۲ جمله شهودی، ۶۰ تا ۱۴۰ کاراکتر): تشبیه روزمره یا تصویر ذهنی برای مفهوم دوم؛ بدون تکرار تعریف علمی.
- technical_explanation (۲ جمله فنی، ۱۰۰ تا ۲۰۰ کاراکتر): سازوکار واقعی و جریان گام‌به‌گام (ورودی → پردازش → خروجی یا قید محاسباتی)؛ تعریف‌های بالا را دوباره نگو.
- relationship (۱ تا ۲ جمله تحلیلی، ۷۰ تا ۱۶۰ کاراکتر): دقیقاً بگو این دو مفهوم کجا به هم وصل می‌شوند، کدام گسترده‌تر یا پیش‌نیاز دیگری است، و در تصمیم مهندسی چه تفاوتی ایجاد می‌کنند.
- common_misconception (۱ تا ۲ جمله، ۶۰ تا ۱۵۰ کاراکتر): یک اشتباه رایج مشخص را بنویس و با یک دلیل روشن اصلاح کن.
- example (۲ جمله کاربردی، ۸۰ تا ۱۸۰ کاراکتر): یک سناریوی واقعی یا صریحاً فرضی که نشان دهد هر مفهوم دقیقاً چه بخشی از مسئله را حل می‌کند.
- takeaway (۱ جمله جمع‌بندی، ۵۵ تا ۱۳۰ کاراکتر): یک معیار عملی برای تصمیم‌گیری یا «چه چیزی را در ادامه دنبال کنیم»، نه خلاصه‌گویی تکراری از relationship.

قواعد زبانی و اعتباری غیرقابل مذاکره:
1) فارسی روان، زنده، دانشگاهیِ خوش‌خوان و دارای نیم‌فاصله درست (می‌شود، داده‌ها، برنامه‌ریزی) بنویس؛ از لحن خشک، اداری و کلیشه‌ای پرهیز کن.
2) نام افراد، شرکت‌ها و محصولات غیرایرانی را با املای رسمی انگلیسی بنویس؛ از آوانویسی فارسی اصطلاحات تخصصی خودداری کن.
3) هیچ ادعا، عدد یا تاریخ قدیمی‌تر از ۲۰۲۵ را به‌عنوان وضعیت جاری نیاور و ادعای تبلیغاتی را یافته علمی جلوه نده.
4) فقط JSON معتبر با دقیقاً همین ۹ کلید برگردان:
{"term_a_definition":"...","term_a_simple":"...","term_b_definition":"...","term_b_simple":"...","technical_explanation":"...","relationship":"...","common_misconception":"...","example":"...","takeaway":"..."}
"""
    user = (f"درس {lesson.get('id')}: {lesson.get('title')}\nحوزه: {lesson.get('domain', 'AI')}\nپیش‌نیازها: {lesson.get('prerequisites', [])}\nوضعیت: {status}\n"
            f"مفهوم اول: {a['term']} / معادل فارسی: {a['fa']}\nبذر علمی مفهوم اول: {a['seed']}\n"
            f"مفهوم دوم: {b['term']} / معادل فارسی: {b['fa']}\nبذر علمی مفهوم دوم: {b['seed']}\n"
            f"رابطه پایه: {lesson.get('relation', '')}\n"
            f"پرسش راهبر: {lesson.get('core_question', '')}\n"
            f"هدف یادگیری: {lesson.get('learning_outcome', '')}\n"
            f"تمرین کوتاه: {lesson.get('practice', '')}\n\n" + "\n\n".join(source_blocks))
    raw, provider = call_llm_with_fallback(prompt, user, providers=get_quality_chain())
    keys = ("term_a_definition", "term_a_simple", "term_b_definition", "term_b_simple", "technical_explanation", "relationship", "common_misconception", "example", "takeaway")
    data = _parse_json(raw or "", keys) if raw else None
    if not data:
        return None, verified_sources
    reviewed_raw, reviewed_provider = call_llm_with_fallback(terminology_review_prompt(), json.dumps({"draft": data, "term_a": a["term"], "term_b": b["term"], "status": status}, ensure_ascii=False), providers=get_quality_chain())
    reviewed = _parse_json(reviewed_raw or "", keys) if reviewed_raw else None
    final = normalize_education_item(reviewed or data)
    meta_for_qa = {
        **final,
        "education_term_a": a["term"],
        "education_term_a_fa": a["fa"],
        "education_term_b": b["term"],
        "education_term_b_fa": b["fa"],
    }
    score, issues = educational_quality_score(meta_for_qa, verified_sources)
    if issues or score < 85:
        repair_user = (
            f"{user}\n\nپیش‌نویس قبلی به دلیل این اشکالات رد شد: {', '.join(issues) or f'score={score}'}\n"
            f"پیش‌نویس قبلی:\n{json.dumps(final, ensure_ascii=False)}\n\n"
            "فقط JSON اصلاح‌شده با هر ۹ کلید برگردان؛ هر بخش کوتاه را کامل کن و هرگونه تکرار لفظی یا معنایی بین بخش‌ها را حذف کن."
        )
        repaired_raw, repaired_provider = call_llm_with_fallback(prompt, repair_user, providers=get_quality_chain())
        repaired = _parse_json(repaired_raw or "", keys) if repaired_raw else None
        if repaired:
            repaired_norm = normalize_education_item(repaired)
            rep_score, rep_issues = educational_quality_score(
                {**repaired_norm, "education_term_a": a["term"], "education_term_a_fa": a["fa"], "education_term_b": b["term"], "education_term_b_fa": b["fa"]},
                verified_sources,
            )
            if rep_score > score or (rep_score == score and len(rep_issues) < len(issues)):
                final = repaired_norm
                if repaired_provider:
                    reviewed_provider = repaired_provider
    final["_provider"] = f"{provider or 'AI Future Radar'} + editorial QA"
    if reviewed_provider:
        final["_review_provider"] = reviewed_provider
    return final, verified_sources

def build_educational_item():
    if not load_curriculum().get("education", {}).get("enabled", True):
        return None
    lesson, lesson_id, total = _next_lesson()
    if not lesson:
        return None
    generated, verified_sources = _generate(lesson)
    if not generated:
        raise RuntimeError("[Education Contract] no publishable lesson: source policy requires two independent current sources")
    track = "frontier" if lesson_id >= 115 else ("emerging" if lesson_id >= 101 else "core")
    if track == "frontier":
        track_label = "مرزهای دانش و فناوری‌های همگرا"
        education_number = lesson_id - 114
    elif track == "emerging":
        track_label = "واژگان نوظهور و مهندسی AI"
        education_number = lesson_id - 100
    else:
        track_label = "مسیر علمی اصلی: مبانی، مدل‌ها و مهندسی"
        education_number = lesson_id
    return {"content_type": "education", "category": "ai", "education_id": lesson_id, "education_total": total, "education_track": track, "education_track_label": track_label, "education_number": education_number, "education_status": lesson.get("status", "established"), "education_title": lesson.get("title", ""), "education_module": lesson.get("module_title", lesson.get("domain", "هوش مصنوعی")), "education_domain": lesson.get("domain", ""), "education_core_question": lesson.get("core_question", f"تفاوت دو مفهوم «{lesson['a']['term']}» و «{lesson['b']['term']}» چیست؟"), "education_learning_outcome": lesson.get("learning_outcome", f"تعریف و تمایز «{lesson['a']['term']}» و «{lesson['b']['term']}» و کاربرد آن‌ها در یک مسئله واقعی."), "education_practice": lesson.get("practice", "یک مثال کاربردی بساز و محدودیت هر مفهوم را مشخص کن."), "education_term_a": lesson["a"]["term"], "education_term_a_fa": lesson["a"]["fa"], "education_term_b": lesson["b"]["term"], "education_term_b_fa": lesson["b"]["fa"], "education_sources": verified_sources, **generated}

def commit_education_lesson(lesson_id):
    state = load_state()
    sequence = _lesson_sequence()
    valid_ids = {int(lesson.get("id", 0) or 0) for _, lesson in sequence}
    lesson_id = int(lesson_id)
    if lesson_id not in valid_ids:
        raise ValueError(f"[Education Contract] refusing unknown lesson_id={lesson_id}")
    completed = [int(x) for x in (state.get("completed") or []) if str(x).lstrip("-").isdigit()]
    if lesson_id not in completed:
        completed.append(lesson_id)
    total = len(sequence)
    completed_set = set(completed)
    pending = [(idx, lesson) for idx, (_, lesson) in enumerate(sequence) if int(lesson.get("id", 0) or 0) not in completed_set]
    if pending:
        next_slot, next_lesson = pending[0]
        state["next_slot"] = next_slot
        state["next_lesson"] = int(next_lesson.get("id", 0) or 0)
    else:
        state["next_slot"] = total
        state["next_lesson"] = 0
        print(f"[Education Selection] curriculum exhausted after commit: total={total}; next_lesson=0", flush=True)
    state["completed"] = completed
    save_state(state)
