"""Clean, scannable, RTL-safe Telegram renderer for Persian AI micro-learning."""
from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import quote

from src.education_editor import normalize_persian_unicode
from src.education_quality import assert_publishable

RLI = "\u2067"
LRI = "\u2066"
PDI = "\u2069"
RLM = "\u200f"
DIVIDER = "━━━━━━━━━━━━━━━━━━━━"
SHORT_DIVIDER = "──────────────"
# Keep the educational renderer aligned with the canonical single-message
# delivery guard so Telegram never rejects an over-budget lesson.
MAX_MESSAGE = 3900
# Exported section ceilings match repository contract; balanced fallback budgets apply below.
MAX_DEFINITION = 650
MAX_SIMPLE = 380
MAX_TECHNICAL = 420
MAX_RELATION = 360
MAX_MISCONCEPTION = 280
MAX_EXAMPLE = 380
MAX_TAKEAWAY = 240


def _e(value: Any, quote: bool = False) -> str:
    raw = normalize_persian_unicode(str(value or ""))
    raw = " ".join(raw.split())
    return html.escape(raw.strip(), quote=quote)


def _fit(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    cut = text[: max(1, limit - 1)].rsplit(" ", 1)[0].rstrip()
    return cut + "…"


def _latin_runs(text: str) -> str:
    parts = re.split(r"(<[^>]+>)", str(text or ""))
    out: list[str] = []
    for part in parts:
        if part.startswith("<") and part.endswith(">"):
            out.append(part)
            continue
        out.append(
            re.sub(
                r"[A-Za-z][A-Za-z0-9@._+/#:&'’(),\-\s]*",
                lambda m: f"{LRI}{m.group(0).rstrip()}{PDI}{m.group(0)[len(m.group(0).rstrip()):]}",
                part,
            )
        )
    return "".join(out)


def _rtl(text: str) -> str:
    # Bidi isolates must never span physical Telegram lines: every visible line
    # receives its own balanced RTL base direction.
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    rendered = []
    for line in raw.split("\n"):
        rendered.append(f"{RLI}{RLM}{_latin_runs(line)}{RLM}{PDI}" if line else "")
    return "\n".join(rendered)


def _english(text: str) -> str:
    return f"{LRI}{_e(text)}{PDI}"


def _term_label(term: str, fa: str) -> str:
    if fa and term:
        return f"{_e(fa)} ({_english(term)})"
    return _e(fa or term)


def _source_lines(item: dict[str, Any], limit: int = 3) -> list[str]:
    out: list[str] = []
    for source in (item.get("education_sources") or [])[:limit]:
        name = str(source.get("name") or "").strip()
        url = _e(source.get("url", ""), quote=True)
        year = str(source.get("year") or "").strip()
        if not name or not url:
            continue
        out.append(_rtl(f"• <a href=\"{url}\">{_e(name)}</a>{f' · {year}' if year else ''}"))
    return out


def _section(icon: str, title: str, body: str, *, quoted: bool = False) -> list[str]:
    header = _rtl(f"<b>{icon} {title}</b>")
    content = _rtl(f"<blockquote>{body}</blockquote>") if quoted else _rtl(body)
    return [header, content]


def _concept(number: str, label: str, definition: str, simple: str) -> list[str]:
    return [
        _rtl(f"<b>{number} {label}</b>"),
        _rtl(f"<blockquote>{definition}</blockquote>"),
        _rtl(f"💡 <b>به زبان ساده:</b> {simple}"),
    ]


def _chatgpt_prompt(item: dict[str, Any]) -> str:
    a = _e(item.get("education_term_a_fa")) or _e(item.get("education_term_a"))
    b = _e(item.get("education_term_b_fa")) or _e(item.get("education_term_b"))
    return (
        f"درباره «{a}» و «{b}» آموزش عمیق اما ساده فارسی ارائه کن؛ "
        "تعریف علمی، سازوکار، مثال، کاربرد، محدودیت و تفاوت‌ها را توضیح بده "
        "و فقط از منابع معتبر ۲۰۲۵+ استفاده کن."
    )


def _chatgpt_cta(item: dict[str, Any]) -> list[str]:
    url = f"https://chatgpt.com/?q={quote(_chatgpt_prompt(item), safe='')}"
    return [_rtl(f"🧠 <a href=\"{url}\"><b>ادامه یادگیری و پرسش عمیق‌تر با ChatGPT</b></a>")]


def _assert_rtl_contract(lines: list[str]) -> None:
    for line in lines:
        if not line or line in {DIVIDER, SHORT_DIVIDER}:
            continue
        if not (line.startswith(RLI) and line.endswith(PDI)):
            raise ValueError(f"Educational RTL contract violated: {line[:80]!r}")


def _render(
    item: dict[str, Any],
    budgets: tuple[int, int, int, int, int, int, int],
    include_sources: bool = True,
) -> tuple[list[str], str]:
    a_label = _term_label(_e(item.get("education_term_a")), _e(item.get("education_term_a_fa")))
    b_label = _term_label(_e(item.get("education_term_b")), _e(item.get("education_term_b_fa")))
    number = int(item.get("education_number", item.get("education_id", 0)) or 0)
    module_name = _e(item.get("education_module", "هوش مصنوعی"))
    definition, simple, technical, relation, misconception, example, takeaway = budgets

    lines: list[str] = [
        _rtl(f"<b>🧠 درس {number:02d} · {module_name}</b>"),
        DIVIDER,
    ]
    if item.get("education_title"):
        lines.append(_rtl(f"<b>{_e(item.get('education_title'))}</b>"))
    if item.get("education_core_question"):
        lines.extend(["", _rtl(f"❓ <i>{_e(_fit(item.get('education_core_question'), 170))}</i>")])
    if item.get("education_learning_outcome"):
        lines.append(_rtl(f"🎯 <b>خروجی این درس:</b> {_e(_fit(item.get('education_learning_outcome'), 170))}"))

    lines.extend(["", *_concept("۱.", a_label, _e(_fit(item.get("term_a_definition"), definition)), _e(_fit(item.get("term_a_simple"), simple)))])
    lines.extend(["", *_concept("۲.", b_label, _e(_fit(item.get("term_b_definition"), definition)), _e(_fit(item.get("term_b_simple"), simple)))])

    lines.extend(["", SHORT_DIVIDER, ""])
    lines.extend(_section("⚙️", "سازوکار فنی", _e(_fit(item.get("technical_explanation"), technical))))
    lines.extend(["", *_section("🔗", "رابطه دو مفهوم", _e(_fit(item.get("relationship"), relation)))])
    lines.extend(["", *_section("⚠️", "برداشت نادرست رایج", _e(_fit(item.get("common_misconception"), misconception)))])
    lines.extend(["", *_section("🧩", "مثال و کاربرد", _e(_fit(item.get("example"), example)))])
    if item.get("education_practice"):
        lines.extend(["", *_section("✍️", "تمرین سریع", _e(_fit(item.get("education_practice"), 180)))])
    lines.extend(["", *_section("📌", "نکته کلیدی", _e(_fit(item.get("takeaway"), takeaway)), quoted=True)])

    lines.extend(["", DIVIDER])
    lines.extend(_chatgpt_cta(item))
    sources = _source_lines(item, 3 if include_sources else 0)
    if sources:
        lines.extend(["", _rtl("<b>📚 منابع منتخب</b>"), *sources])

    _assert_rtl_contract(lines)
    return lines, "\n".join(lines).strip()


def format_educational_post(item: dict[str, Any]) -> str:
    verified = assert_publishable(item, item.get("education_sources") or [], minimum_score=85)
    item["education_sources"] = verified
    budget_sets = (
        (MAX_DEFINITION, MAX_SIMPLE, MAX_TECHNICAL, MAX_RELATION, MAX_MISCONCEPTION, MAX_EXAMPLE, MAX_TAKEAWAY),
        (380, 220, 300, 240, 210, 250, 175),
        (310, 185, 250, 200, 180, 210, 150),
        (250, 155, 210, 170, 155, 175, 130),
    )
    for budgets in budget_sets:
        for include_sources in (True, False):
            _, result = _render(item, budgets, include_sources=include_sources)
            if len(result) <= MAX_MESSAGE:
                return result
    lines, _ = _render(item, budget_sets[-1], include_sources=False)
    kept: list[str] = []
    for line in lines:
        candidate = "\n".join(kept + [line]).strip()
        if len(candidate) <= MAX_MESSAGE:
            kept.append(line)
        else:
            break
    result = "\n".join(kept).strip()
    if len(result) > MAX_MESSAGE:
        raise ValueError(f"Educational post exceeds single-message budget: {len(result)} characters")
    return result
