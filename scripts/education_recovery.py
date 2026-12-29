"""Fail-closed recovery for the independent Education product stream."""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import production_entrypoint
import production_resilient_runner
import src.educational_content as educational_content
from src.education_dynamic_sources import rank_verified_sources
from src.education_source_policy import assess_source, validate_current_sources


def _deterministic_education_item(lesson: dict, verified_sources: list[dict]) -> dict:
    a, b = lesson["a"], lesson["b"]
    title = str(lesson.get("title", "")).strip() or f"{a['fa']} و {b['fa']}"
    domain = str(lesson.get("domain", "")).strip() or "هوش مصنوعی"
    relation = str(lesson.get("relation", "")).strip() or (
        f"{a['fa']} چارچوب اصلی را تعیین می‌کند و {b['fa']} بخشی مشخص از اجرا یا مدل‌سازی را می‌سازد."
    )
    source_names = [str(s.get("name", "")).strip() for s in verified_sources[:2] if str(s.get("name", "")).strip()]
    source_note = " و ".join(source_names) if source_names else "منابع علمی جاری درس"
    practice = str(lesson.get("practice", "")).strip()
    default_example = (
        f"نخست سهم {a['fa']} را در صورت‌بندی مسئله مشخص می‌کند و سپس نقش {b['fa']} را در ارزیابی خروجی می‌سنجد."
    )
    example_body = (
        f"به‌صورت فرضی، فرض کن یک تیم مهندسی در حوزه {domain} قصد دارد روی مسئله «{title}» کار کند: "
        f"{practice or default_example}"
    )
    return {
        "content_type": "education", "category": "ai",
        "education_id": int(lesson.get("id", 0) or 0),
        "education_status": lesson.get("status", "established"),
        "education_title": title,
        "education_term_a": a["term"], "education_term_a_fa": a["fa"],
        "education_term_b": b["term"], "education_term_b_fa": b["fa"],
        "term_a_definition": a["seed"].strip(),
        "term_a_simple": f"اگر بخواهیم از زاویه کاربرد روزمره نگاه کنیم، {a['fa']} کمک می‌کند صورت مسئله در «{domain}» روشن و قابل‌سنجش بماند.",
        "term_b_definition": b["seed"].strip(),
        "term_b_simple": f"در عمل، {b['fa']} مثل لایه تخصصی‌تری عمل می‌کند که جزئیات اجرا، تصمیم یا یادگیری را در پروژه مشخص می‌کند.",
        "technical_explanation": (
            f"از دیدگاه محاسباتی و مهندسی، در تحلیل «{title}» ابتدا ورودی و قیدهای مسئله با معیارهای {a['term']} "
            f"مدل می‌شوند و سپس رفتار عملیاتی از طریق سازوکار {b['term']} کنترل یا اندازه‌گیری می‌شود؛ جزئیات بیشتر در {source_note} مستند شده است."
        ),
        "relationship": relation,
        "common_misconception": (
            f"یک خطای رایج این است که {a['fa']} و {b['fa']} یکسان در نظر گرفته شوند، "
            "درحالی‌که در طراحی سامانه، سطح انتزاع و معیار ارزیابی این دو با هم تفاوت دارد."
        ),
        "example": example_body,
        "takeaway": (
            f"پیش از انتخاب ابزار یا معماری در پروژه‌های {domain}، ابتدا مشخص کن نیاز اصلی به سطح {a['term']} برمی‌گردد یا {b['term']}."
        ),
        "education_module": lesson.get("module_title", domain), "education_domain": domain,
        "education_core_question": lesson.get("core_question", f"تفاوت {a['term']} و {b['term']} چیست؟"),
        "education_learning_outcome": lesson.get("learning_outcome", f"تعریف و تمایز {a['term']} و {b['term']} در یک مسئله واقعی."),
        "education_practice": practice or "یک مثال کاربردی بساز و محدودیت هر مفهوم را مشخص کن.",
        "education_sources": verified_sources,
        "_provider": "deterministic curriculum fallback",
        "_review_provider": "source-grounded deterministic QA",
    }


def _collect_verified_current_sources(lesson: dict) -> list[dict]:
    """Probe the central dynamic candidate pool and fail over automatically."""
    verified_sources: list[dict] = []
    candidates = educational_content._source_candidates(lesson)
    print(
        f"[Education Recovery] dynamic source candidates lesson={int(lesson.get('id', 0) or 0)} count={len(candidates)}",
        flush=True,
    )
    for source in candidates:
        url = str(source.get("url", "")).strip()
        if not url:
            continue
        excerpt, detected_year = educational_content._fetch_reference(url)
        if not excerpt:
            print(f"[Education Recovery] dynamic source retrieval failed url={url}", flush=True)
            continue
        declared = source.get("year")
        declared_year = int(declared) if str(declared or "").isdigit() else None
        assessment = assess_source(
            url=url,
            reachable=True,
            detected_year=detected_year,
            declared_year=declared_year,
        )
        if not assessment.get("current"):
            print(
                f"[Education Recovery] dynamic source rejected status={assessment.get('status')} url={url}",
                flush=True,
            )
            continue
        verified_sources.append({
            **source,
            "year": assessment.get("year", detected_year if detected_year is not None else declared_year),
            "current_verified": True,
            "current_status": assessment.get("status"),
            "organization": assessment.get("organization"),
            "authority_tier": assessment.get("authority_tier"),
            "authority_score": assessment.get("authority_score"),
        })

    ranked_sources = rank_verified_sources(verified_sources)
    ok, verified, reason = validate_current_sources(ranked_sources)
    print(
        f"[Education Recovery] dynamic source contract ok={ok} candidates={len(candidates)} verified={len(verified)} reason={reason}",
        flush=True,
    )
    return verified if ok else []


def _build_with_deterministic_recovery() -> dict | None:
    lesson, lesson_id, total = educational_content._next_lesson()
    if not lesson or not int(lesson_id):
        return None
    verified_sources = _collect_verified_current_sources(lesson)
    if len(verified_sources) < 2:
        return None
    item = _deterministic_education_item(lesson, verified_sources)
    item["education_total"] = total
    item["education_track"] = "frontier" if lesson_id >= 115 else ("emerging" if lesson_id >= 101 else "core")
    item["education_track_label"] = "مرزهای دانش و فناوری‌های همگرا" if lesson_id >= 115 else ("واژگان نوظهور و مهندسی AI" if lesson_id >= 101 else "مسیر علمی اصلی: مبانی، مدل‌ها و مهندسی")
    item["education_number"] = lesson_id - 114 if lesson_id >= 115 else (lesson_id - 100 if lesson_id >= 101 else lesson_id)
    print(f"[Education Recovery] deterministic lesson fallback selected lesson={lesson_id}", flush=True)
    return item


def main() -> int:
    cadence = production_entrypoint._load_cadence()
    run_number = int(cadence.get("run_number", 0) or 0)
    last_education_run = int(cadence.get("last_education_run", -1) or -1)
    if run_number > 0 and last_education_run == run_number:
        print(
            f"[Education Recovery] skipped: education already confirmed in current run={run_number}; duplicate prevented",
            flush=True,
        )
        return 0
    forced = os.getenv("FORCE_EDUCATION_PUBLICATION", "").strip().lower() in {"1", "true", "yes"}
    now = production_entrypoint._tehran_now()
    due, slot = production_entrypoint._education_is_due(now, cadence.get("last_education_slot", ""))
    education_lag = max(0, run_number - last_education_run) if last_education_run > 0 else 0
    lag_threshold = int(os.getenv("EDUCATION_LAG_RECOVERY_THRESHOLD", "9") or 9)
    if not due and not forced and education_lag >= lag_threshold:
        due = True
        slot = slot or f"recovery:{run_number}"
        print(
            f"[WARN] [Education Lag] runs_since_last_education={education_lag} "
            f"last_education_run={last_education_run} threshold={lag_threshold}; forcing education_due=True",
            flush=True,
        )
    if forced:
        due = True
        slot = f"manual-validation:{now.date().isoformat()}"
        print("[Education Recovery] CONTROLLED MANUAL VALIDATION MODE enabled", flush=True)
    print(f"[Education Recovery] due={due} slot={slot} last_slot={cadence.get('last_education_slot', '')} last_run={cadence.get('last_education_run', 0)}", flush=True)
    if not due:
        print("[Education Recovery] no recovery required", flush=True)
        return 0
    try:
        lesson, lesson_id, total = educational_content._next_lesson()
        if not lesson or not int(lesson_id):
            cadence = production_entrypoint._load_cadence()
            cadence["last_education_slot"] = slot or cadence.get("last_education_slot", "")
            cadence["last_education_run"] = run_number
            production_entrypoint._save_cadence(cadence)
            print(f"[Education Recovery] EXHAUSTED total={total} completed={len(educational_content._completed_ids())}; no lesson reuse permitted; slot recorded", flush=True)
            return 0
    except Exception as exc:
        print(f"[Education Recovery] exhaustion check failed: {exc!r}; continuing normal recovery", flush=True)
    ok = production_resilient_runner._publish_education_after_news(run_number)
    if not ok and int(cadence.get("last_education_run", -1) or -1) != run_number:
        print("[Education Recovery] normal publisher did not confirm; checking deterministic source-grounded fallback", flush=True)
        try:
            item = _build_with_deterministic_recovery()
            if item:
                from src.educational_content import commit_education_lesson
                from src.educational_telegram_style import format_educational_post
                from src.telegram_feedback import load_feedback, register_post, save_feedback
                from src.telegram_single_delivery import send
                text = format_educational_post(item)
                outcome = send(text, image_url="", source_link=str(item.get("link") or item.get("url") or ""))
                message_id = getattr(outcome, "message_id", None) if outcome is not None else None
                if message_id is None and isinstance(outcome, dict):
                    message_id = outcome.get("message_id")
                if message_id is not None:
                    chat_id = getattr(outcome, "chat_id", None) if outcome is not None else None
                    if chat_id is None and isinstance(outcome, dict):
                        chat_id = outcome.get("chat_id")
                    store = load_feedback(production_entrypoint.FEEDBACK_PATH)
                    meta = outcome.as_dict() if hasattr(outcome, "as_dict") else {"message_id": message_id, "chat_id": chat_id}
                    register_post(store, meta, {**item, "content_type": "education", "publication_identity": f"education:{int(item.get('education_id', 0) or 0)}"})
                    save_feedback(store, production_entrypoint.FEEDBACK_PATH)
                    commit_education_lesson(int(item["education_id"]))
                    cadence["last_education_run"] = run_number
                    print(f"[Education Publication] deterministic fallback confirmed lesson={item['education_id']} message_id={message_id}", flush=True)
                    ok = True
        except Exception as exc:
            print(f"[Education Recovery] deterministic fallback failed: {exc!r}", flush=True)
            traceback.print_exc()
    if not ok:
        print(f"[Education Recovery] FAILED slot={slot}; Education remains due", flush=True)
        return 1
    cadence = production_entrypoint._load_cadence()
    cadence["last_education_slot"] = slot or cadence.get("last_education_slot", "")
    cadence["last_education_run"] = run_number
    production_entrypoint._save_cadence(cadence)
    print(f"[Education Published] CONFIRMED lesson_slot={slot} run={run_number} telegram_delivery=successful", flush=True)
    print(f"[Education Recovery] CONFIRMED slot={slot} run={run_number} publication_attempt=successful", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
