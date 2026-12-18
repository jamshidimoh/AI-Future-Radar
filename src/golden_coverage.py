"""Run-level coverage telemetry for the Golden Priority discovery lane.

The report measures observed candidates, not guaranteed recall or source uptime.
A missing result is never interpreted as proof that a source was unavailable.
"""
from __future__ import annotations

import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _fold(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


def _item_text(item: dict[str, Any]) -> str:
    return _fold(" ".join(str(item.get(key) or "") for key in (
        "title", "summary", "description", "evidence_text", "key_quote", "speakers", "watch_person", "leader", "guest",
    )))


def _person_mentions(text: str, name: str) -> bool:
    aliases = {
        "geoffrey hinton": ("geoff hinton",),
        "yann lecun": ("yann le cun", "yann le-cun"),
        "fei-fei li": ("fei fei li",),
        "yuval noah harari": ("yuval harari",),
    }
    candidates = (name, *aliases.get(name.casefold(), ()))
    return any(_fold(candidate) in text for candidate in candidates)


def build_golden_coverage_report(
    raw_items: list[dict[str, Any]],
    tagged_items: list[dict[str, Any]],
    policy: dict[str, Any],
    *,
    query_plan: list[dict[str, Any]] | None = None,
    youtube_channels: list[dict[str, Any]] | None = None,
    rss_sources: list[dict[str, Any]] | None = None,
    run_id: str | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Summarize discovery observations for every configured Golden person."""
    people = [str(name).strip() for name in policy.get("people", []) if str(name).strip()]
    plan = list(query_plan or [])
    queries_by_person: dict[str, Counter[str]] = {}
    for query in plan:
        person = str(query.get("watch_person") or "").strip()
        if not person:
            continue
        fmt = str(query.get("leader_format") or query.get("content_type") or "unspecified")
        queries_by_person.setdefault(person.casefold(), Counter())[fmt] += 1

    mentions_by_person: Counter[str] = Counter()
    for item in raw_items or []:
        text = _item_text(item)
        for person in people:
            if _person_mentions(text, person):
                mentions_by_person[person] += 1

    qualifying_by_person: Counter[str] = Counter()
    source_counts: Counter[str] = Counter()
    source_type_counts: Counter[str] = Counter()
    content_type_counts: Counter[str] = Counter()
    candidate_rows: list[dict[str, str]] = []
    for item in tagged_items or []:
        if not item.get("golden_priority"):
            continue
        person = str(item.get("watch_person") or item.get("leader") or "").strip()
        if person:
            qualifying_by_person[person] += 1
        source = str(item.get("source") or item.get("source_name") or item.get("source_domain") or "unknown")
        source_type = str(item.get("source_type") or "unknown")
        content_type = str(item.get("content_type") or "unknown")
        source_counts[source] += 1
        source_type_counts[source_type] += 1
        content_type_counts[content_type] += 1
        candidate_rows.append({
            "person": person or "unknown",
            "title": str(item.get("title") or "")[:240],
            "published": str(item.get("published") or item.get("published_at") or ""),
            "source": source,
            "source_type": source_type,
            "content_type": content_type,
            "url": str(item.get("canonical_url") or item.get("link") or item.get("url") or ""),
        })

    rows: list[dict[str, Any]] = []
    for person in people:
        plan_counts = queries_by_person.get(person.casefold(), Counter())
        rows.append({
            "person": person,
            "planned_queries": sum(plan_counts.values()),
            "query_formats": dict(sorted(plan_counts.items())),
            "raw_mentions": int(mentions_by_person.get(person, 0)),
            "qualifying_candidates": int(qualifying_by_person.get(person, 0)),
            "status": "observed" if qualifying_by_person.get(person, 0) else (
                "mentioned_but_not_qualified" if mentions_by_person.get(person, 0) else "no_qualifying_result_observed"
            ),
        })

    observed_people = len([row for row in rows if int(row["qualifying_candidates"]) > 0])
    total_people = len(rows)
    timestamp = generated_at or datetime.now(timezone.utc).isoformat()
    return {
        "schema_version": 1,
        "report_type": "golden_priority_discovery_coverage",
        "generated_at": timestamp,
        "run_id": str(run_id or os.getenv("GITHUB_RUN_ID") or os.getenv("RADAR_RUN_ID") or "local"),
        "effective_from": str(policy.get("effective_from") or ""),
        "people_total": total_people,
        "people_with_qualifying_candidates": observed_people,
        "people_observed_coverage_percent": round(100.0 * observed_people / total_people, 1) if total_people else 0.0,
        "raw_items_seen": len(raw_items or []),
        "qualifying_golden_candidates": len(candidate_rows),
        "query_plan": {
            "total_person_queries": len(plan),
            "formats": dict(sorted(Counter(str(q.get("leader_format") or q.get("content_type") or "unspecified") for q in plan).items())),
        },
        "configured_public_sources": {
            "youtube_channels": [str(x.get("name") or "") for x in (youtube_channels or []) if isinstance(x, dict)],
            "rss_sources": [str(x.get("name") or "") for x in (rss_sources or []) if isinstance(x, dict)],
        },
        "qualifying_candidates_by_source": dict(sorted(source_counts.items())),
        "qualifying_candidates_by_source_type": dict(sorted(source_type_counts.items())),
        "qualifying_candidates_by_content_type": dict(sorted(content_type_counts.items())),
        "people": rows,
        "candidate_sample": candidate_rows[:100],
        "interpretation": {
            "coverage_metric": "share of configured people with at least one dated, qualifying Golden candidate observed in this run",
            "not_a_recall_measure": True,
            "source_attempt_status": "not_instrumented_by_current_fetcher_contract",
            "no_result_does_not_mean_source_unavailable": True,
        },
        "limitations": [
            "This report measures candidates observed by the current public discovery paths; it cannot establish complete recall.",
            "A person with no qualifying candidate may have had no new public content, may not have been indexed, or may have been missed by a source.",
            "Per-source request success/failure is not exposed by all current fetcher contracts and is therefore not inferred.",
            "Closed, private, unindexed, or API-restricted content is outside guaranteed coverage.",
        ],
    }


def write_golden_coverage_report(report: dict[str, Any], output_path: str | Path) -> Path:
    """Write one machine-readable JSON report for the current workflow run."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path
