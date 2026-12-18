"""Independent, date-bounded Tier-0 policy for the Golden Priority lane."""
from __future__ import annotations

from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import yaml

from src.interview_evidence import has_interview_evidence

ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = ROOT / "config" / "golden_priority.yaml"
VOICE_MARKERS = (
    "interview", "podcast", "talk", "lecture", "keynote", "conversation",
    "discussion", "fireside", "q&a", "transcript", "opinion", "essay",
    "statement", "tweet", "thread", "مصاحبه", "پادکست", "گفتگو", "گفت‌وگو",
    "اظهارنظر", "بیانیه", "دیدگاه",
)
PERSON_ALIASES = {
    "yuval noah harari": ("yuval harari",),
    "geoffrey hinton": ("geoff hinton",),
    "yann lecun": ("yann le cun", "yann le-cun"),
    "fei-fei li": ("fei fei li",),
}
_REPORTED_ATTRIBUTION_MARKERS = (
    "said", "says", "wrote", "writes", "posted", "tweeted", "argued", "argues",
    "warned", "warns", "predicted", "predicts", "according to", "stated", "states",
)


def _normalized_person_text(value: Any) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _author_matches_person(author: Any, person: str) -> bool:
    import re

    author_text = _normalized_person_text(author)
    canonical = _normalized_person_text(person)
    aliases = tuple(_normalized_person_text(x) for x in PERSON_ALIASES.get(canonical, ()))
    if not author_text or not canonical:
        return False
    return any(
        re.search(rf"(?<![a-z0-9]){re.escape(candidate)}(?![a-z0-9])", author_text)
        for candidate in (canonical, *aliases) if candidate
    )


def load_golden_priority_policy(path: str | Path = POLICY_PATH) -> dict[str, Any]:
    payload = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(payload, dict) or not payload.get("enabled", False):
        return {"enabled": False, "people": [], "effective_from": "2026-12-10"}
    people = [str(x).strip() for x in payload.get("people", []) if str(x).strip()]
    if not 20 <= len(people) <= 25 or len({x.casefold() for x in people}) != len(people):
        raise ValueError("Golden Priority must contain 20–25 unique people")
    date.fromisoformat(str(payload.get("effective_from") or ""))
    return {**payload, "people": people}


def _published_date(item: dict[str, Any]) -> date | None:
    for key in ("published", "published_at", "publication_date", "date", "published_date"):
        raw = str(item.get(key) or "").strip()
        if not raw:
            continue
        try:
            value = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
            parsed = datetime.fromisoformat(value)
        except ValueError:
            try:
                parsed = parsedate_to_datetime(raw)
            except (TypeError, ValueError, OverflowError):
                continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.date()
    return None


def _person_name(item: dict[str, Any], people: set[str]) -> str:
    aliases = {
        alias.casefold(): canonical
        for canonical, variants in PERSON_ALIASES.items()
        for alias in (canonical, *variants)
        if canonical in people
    }
    for key in ("watch_person", "leader", "person_name", "person", "speaker", "interviewee", "guest", "author", "byline", "creator"):
        raw = str(item.get(key) or "").strip()
        if raw.casefold() in aliases:
            return aliases[raw.casefold()]
    text = " ".join(str(item.get(k) or "") for k in ("title", "summary", "description", "speakers"))
    folded = text.casefold()
    for name in sorted(people, key=len, reverse=True):
        if name in folded:
            return name
        for alias in PERSON_ALIASES.get(name, ()):
            if alias.casefold() in folded:
                return name
    return ""


def _is_voice_or_statement(item: dict[str, Any], policy: dict[str, Any], person: str = "") -> bool:
    ctype = str(item.get("content_type") or "").strip().casefold().replace("-", "_")
    voice_types = {"interview", "podcast", "talk", "lecture", "conversation", "discussion", "fireside", "interviews_podcasts"}
    if ctype in voice_types:
        candidate = dict(item)
        if person:
            candidate.setdefault("leader", person)
            candidate.setdefault("watch_person", person)
            candidate.setdefault("is_leader_watch", True)
        return has_interview_evidence(candidate)
    text = " ".join(str(item.get(k) or "") for k in ("title", "summary", "description", "key_quote", "evidence_text")).casefold()
    if ctype == "keynote":
        if "keynote" in text or "سخنرانی" in text:
            return True
        candidate = dict(item)
        if person:
            candidate.setdefault("leader", person)
            candidate.setdefault("watch_person", person)
            candidate.setdefault("is_leader_watch", True)
        candidate["content_type"] = "talk"
        return has_interview_evidence(candidate)
    if ctype == "leader_signal":
        classification = item.get("leader_signal_classification") or {}
        return bool(
            isinstance(classification, dict)
            and classification.get("accepted")
            and (
                classification.get("interview")
                or item.get("direct_post_verified")
                or item.get("reported_statement_verified")
            )
        )
    statement_markers = (
        "said", "says", "argues", "warns", "predicts", "writes", "wrote",
        "posted", "tweeted", "statement", "according to", "opinion", "essay",
        "thread", "direct quote", "اظهار کرد", "اظهار داشت", "می‌گوید", "گفت",
        "دیدگاه", "بیانیه",
    )
    author = " ".join(str(item.get(key) or "") for key in ("source_author", "author", "byline", "creator"))
    author_match = bool(person and _author_matches_person(author, person))
    if ctype in {"social_post", "direct_statement", "tweet", "thread"}:
        if item.get("direct_post_verified"):
            return author_match
        if item.get("reported_statement_verified"):
            return bool(person and any(marker in text for marker in _REPORTED_ATTRIBUTION_MARKERS))
        return False
    if ctype == "reported_statement":
        return bool(
            item.get("reported_statement_verified")
            and person
            and any(marker in text for marker in _REPORTED_ATTRIBUTION_MARKERS)
        )
    if ctype == "opinion":
        return author_match
    if ctype == "quote":
        return bool(str(item.get("key_quote") or "").strip()) and (
            author_match or bool(person and _normalized_person_text(person) in _normalized_person_text(text))
        )
    if ctype == "leader_signal":
        classification = item.get("leader_signal_classification") or {}
        return bool(
            isinstance(classification, dict)
            and classification.get("accepted")
            and (classification.get("interview") or item.get("direct_post_verified") or item.get("reported_statement_verified"))
        )
    return any(marker in text for marker in VOICE_MARKERS) or bool(str(item.get("key_quote") or "").strip())


def apply_golden_priority(items: list[dict[str, Any]], policy: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Tag only post-cutoff, dated voice/statement signals from the 20 canonical people.

    Items outside the Golden lane are returned unchanged; old or undated items by a
    Golden person are not silently promoted. Source, evidence, dedup and Persian QA
    remain downstream requirements.
    """
    policy = policy or load_golden_priority_policy()
    if not policy.get("enabled", False):
        return list(items or [])
    canonical_people = {
        str(x).strip().casefold(): str(x).strip()
        for x in policy.get("people", [])
        if str(x).strip()
    }
    people = set(canonical_people)
    cutoff = date.fromisoformat(str(policy.get("effective_from") or "2026-12-10"))
    output: list[dict[str, Any]] = []
    dropped_old = 0
    for raw in items or []:
        item = dict(raw)
        person = _person_name(item, people)
        person = canonical_people.get(person.casefold(), person) if person else ""
        if not person or not _is_voice_or_statement(item, policy, person):
            output.append(item)
            continue
        published = _published_date(item)
        if published is None or published < cutoff:
            dropped_old += 1
            output.append(item)
            continue
        item["watch_person"] = person
        item["leader"] = person
        item["is_leader_watch"] = True
        item["leader_watch_protected"] = True
        item["golden_priority"] = True
        item["golden_priority_policy"] = str(policy.get("policy_id") or "golden_priority")
        item["golden_priority_since"] = cutoff.isoformat()
        item["protected_content"] = True
        item["protected_reason"] = "golden_priority_global_thought_leader"
        item["priority_tier"] = 0
        item["_rank_is_tier0"] = True
        item["protected_slot"] = True
        item["priority_story_people"] = [person]
        output.append(item)
    if dropped_old:
        print(f"[Golden Priority Date Gate] not_promoted_old_or_undated={dropped_old} since={cutoff.isoformat()}", flush=True)
    print(f"[Golden Priority] enabled=true people={len(people)} tagged={sum(bool(x.get('golden_priority')) for x in output)} score_independent=true quota_exempt=true", flush=True)
    return output
