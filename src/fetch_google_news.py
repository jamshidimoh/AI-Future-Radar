"""دریافت اخبار به‌روز از Google News RSS با متادیتای کیفیت و Leader Watchlist."""
import calendar
import logging
import random
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

import feedparser
import requests
import yaml

from src.source_authority import resolve_google_news_tier
from src.source_exclusions import is_excluded_source_text, is_excluded_source_url

logger = logging.getLogger(__name__)

_FEED_TIMEOUT_SECONDS = 8
_MAX_WORKERS = 4
_MAX_RETRIES = 1
_RETRY_STATUS_CODES = {429, 500, 502, 503, 504}
_CIRCUIT_BREAK_AFTER = 3
_ROOT = Path(__file__).resolve().parents[1]
_SUPPLEMENTAL_QUERY_PATH = _ROOT / "config" / "radar_google_news_queries.yaml"
_LEADER_WATCHLIST_PATH = _ROOT / "config" / "leader_watchlist.yaml"
_PIONEERS_PATH = _ROOT / "config" / "pioneers.yaml"
# Generic companion-discovery vocabulary. It deliberately avoids source-, person-,
# geography-, or platform-specific terms so the same mechanism works for every watch person.
_LEADER_SIGNAL_TERMS = (
    "statement", "says", "said", "argues", "argued", "warns", "warned", "predicts", "predicted",
    "calls for", "called for", "supports", "opposes", "criticizes", "criticised", "defends",
    "interview", "podcast", "talk", "keynote", "conversation", "discussion", "fireside",
    "transcript", "analysis", "analyses", "perspective", "opinion", "essay", "commentary",
    "forecast", "prediction", "outlook", "vision", "future", "implications", "impact",
    "research", "study", "technology", "artificial intelligence", "AI", "AGI",
)
_LEADER_INTERVIEW_EVIDENCE_TERMS = (
    "interview", "podcast", "talk", "keynote", "speech", "lecture", "conversation", "discussion", "fireside", "q&a",
    "transcript", "in conversation", "speaks with", "talks with",
)
_LEADER_SOCIAL_SIGNAL_TERMS = (
    "tweet", "tweets", "post", "posts", "posted", "writes", "wrote", "statement",
    "direct quote", "thread", "opinion", "essay", "warns", "argues", "predicts",
    "blog", "blog post", "newsletter", "substack", "op-ed", "column", "testimony",
    "open letter", "memo", "press conference", "remarks", "authored", "writes on",
)
_LEADER_ACTIVITY_EVIDENCE_TERMS = (
    "statement", "say", "said", "says", "admits", "admitted", "admit", "criticiz", "criticis", "criticise", "criticize",
    "slams", "slam", "attacks", "attacked", "attack", "warn", "warns", "warned", "call for", "calls for", "called for",
    "urge", "urges", "urged", "oppose", "opposes", "opposed", "support", "supports", "supported", "back", "backs", "backed",
    "reject", "rejects", "rejected", "deny", "denies", "denied", "defend", "defends", "defended", "announce", "announced",
    "launch", "launched", "release", "released", "unveil", "unveiled", "introduce", "introduced", "acquire", "acquired",
    "acquisition", "investment", "invested", "funding", "founded", "appointed", "appoints", "joins", "partnership",
    "research project", "initiative", "product", "model", "platform", "steps down", "steps aside", "steps up",
    "reshuffle", "reorganize", "reorganise", "vision", "outlook", "forecast", "predicts", "prediction", "timeline",
    "believes", "believe", "argues", "argue", "claims", "claimed", "notes", "noted", "points out", "said that",
)
_LEADER_ANALYTICAL_SIGNAL_TERMS = (
    "will ", "would ", "could ", "may ", "until ", "by 202", "future", "forecast", "prediction", "outlook", "timeline",
    "singularity", "existential", "consciousness", "sentience", "intimacy", "economy", "economic", "jobs", "workforce",
    "labor", "work", "society", "governance", "rules", "regulation", "risk", "safety", "business", "industry",
    "adoption", "deployment", "transformation", "impact", "implications", "reasoning", "intelligence",
    "electricity", "power demand", "energy infrastructure", "compute capacity", "compute bottleneck", "data center power",
)
_LEADER_STRONG_CONTEXT_TERMS = (
    "ai", "artificial intelligence", "agi", "machine learning", "robot", "robotics", "chip", "chips", "semiconductor",
    "compute", "computing", "data center", "datacenter", "space", "spacex", "tesla", "xai", "openai", "anthropic",
    "deepmind", "nvidia", "meta", "google", "microsoft", "apple", "amazon", "technology", "tech", "europe", "eu",
    "european", "regulation", "regulatory", "policy", "government", "law", "legislation", "governance", "safety", "risk",
    "future", "innovation", "economy", "education", "jobs", "labor", "workforce", "health", "science", "research",
    "consciousness", "cognition", "cognitive science", "philosophy of mind", "philosophy of science",
    "sentience", "qualia", "neuroscience", "predictive processing", "integrated information",
    "global workspace", "quantum", "biotechnology", "gene editing", "crispr",
    "infrastructure", "energy", "electricity", "electric power", "power demand", "power supply", "power grid", "grid", "data center power", "data centre power", "compute capacity", "compute bottleneck", "autonomy", "cybersecurity", "security", "consciousness", "singularity", "intimacy",
)
_LEADER_SIGNAL_CONTEXT_TERMS = (
    *_LEADER_STRONG_CONTEXT_TERMS,
    "economy", "education", "jobs", "labor", "workforce", "health",
)
# Keep a bounded safety cap, but large enough to cover the current watchlist without
# silently dropping later people from generic companion discovery.
_MAX_LEADER_SIGNAL_QUERIES = 220
_PRIMARY_SOCIAL_DOMAINS = frozenset({"x.com", "twitter.com", "linkedin.com", "bsky.app"})
_PERSON_AUTHOR_ALIASES = {
    "yuval noah harari": ("yuval harari",),
    "geoffrey hinton": ("geoff hinton",),
    "yann lecun": ("yann le cun", "yann le-cun"),
    "fei-fei li": ("fei fei li",),
}
_REPORTED_STATEMENT_MARKERS = (
    "said", "says", "wrote", "writes", "posted", "tweeted", "argued", "argues",
    "warned", "warns", "predicted", "predicts", "according to", "stated", "states",
)


def _normalized_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _author_matches_watch_person(author: str, watch_person: str) -> bool:
    author_text = _normalized_name(author)
    person = _normalized_name(watch_person)
    if not author_text or not person:
        return False
    aliases = _PERSON_AUTHOR_ALIASES.get(person, ())
    return any(
        re.search(rf"(?<![a-z0-9]){re.escape(candidate)}(?![a-z0-9])", author_text)
        for candidate in (person, *(_normalized_name(alias) for alias in aliases))
        if candidate
    )


def _contains_any_phrase(text: str, terms: tuple[str, ...]) -> bool:
    normalized = str(text or "").casefold()
    return any(
        re.search(rf"(?<!\w){re.escape(term.casefold())}(?!\w)", normalized)
        for term in terms
    )


def _parse_feed(url):
    last_error: BaseException | None = None
    for attempt in range(_MAX_RETRIES + 1):
        try:
            response = requests.get(url, timeout=_FEED_TIMEOUT_SECONDS, headers={"User-Agent": "Mozilla/5.0 (compatible; AI-Future-Radar/1.0; +https://github.com/jamshidimoh/AI-Future-Radar)", "Accept": "application/rss+xml, application/xml, text/xml, */*", "Cache-Control": "no-cache"})
            if response.status_code in _RETRY_STATUS_CODES:
                last_error = requests.HTTPError(f"HTTP {response.status_code}")
                if attempt < _MAX_RETRIES:
                    time.sleep(1.0 + random.uniform(0.1, 0.4)); continue
            response.raise_for_status(); return feedparser.parse(response.content)
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
            last_error = exc
            logger.warning("Google News feed parse failed for %s: %s", url, exc, exc_info=True)
            if attempt < _MAX_RETRIES:
                time.sleep(1.0 + random.uniform(0.1, 0.4))
    if last_error is not None:
        raise last_error
    raise RuntimeError(f"Google News feed fetch failed without error details for {url}")


def _load_supplemental_queries():
    if not _SUPPLEMENTAL_QUERY_PATH.exists():
        return []
    try:
        payload = yaml.safe_load(_SUPPLEMENTAL_QUERY_PATH.read_text(encoding="utf-8")) or {}
        queries = payload.get("google_news_queries", [])
        return [dict(q) for q in queries if isinstance(q, dict) and str(q.get("query") or "").strip()]
    except (OSError, UnicodeDecodeError, yaml.YAMLError, TypeError, ValueError) as exc:
        logger.warning("Supplemental Google News query registry unavailable: %s", exc, exc_info=True)
        return []


def _load_pioneer_priorities() -> dict[str, int]:
    """Load numeric expert priorities used only to order discovery queries."""
    try:
        payload = yaml.safe_load(_PIONEERS_PATH.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError, TypeError, ValueError):
        return {}
    rows = payload.get("people", []) if isinstance(payload, dict) else []
    priorities: dict[str, int] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip().casefold()
        if not name:
            continue
        try:
            priority = int(float(row.get("priority", 0) or 0))
        except (TypeError, ValueError):
            priority = 0
        priorities[name] = max(priority, priorities.get(name, 0))
    return priorities


def _query_content_type_priority(q: dict) -> int:
    ctype = str(q.get("content_type") or "").strip().casefold()
    return {
        # High-value product and strategy queries must survive the bounded
        # discovery budget before redundant secondary person-query variants.
        "product_news": 10,
        "leader_signal": 9,
        "direct_statement": 9,
        "social_post": 7,
        "interview": 7,
        "podcast": 7,
        "talk": 6,
        "conversation": 6,
        "research": 2,
    }.get(ctype, 1)


def _is_strong_curated_query(q: dict) -> bool:
    preferred_source = str(q.get("preferred_source") or "").strip()
    query_text = str(q.get("query") or "").strip().lower()
    return bool(q.get("curated_discovery") or preferred_source or query_text.startswith("site:"))


def _load_watchlist_people_queries():
    """Generate two independent discovery paths for every watched expert.

    The first query targets long-form voice formats; the second targets direct
    public statements/posts and attributed opinions. Both carry topical context
    so a passing mention or unrelated personal story is not promoted as an AI signal.
    """
    try:
        payload = yaml.safe_load(_LEADER_WATCHLIST_PATH.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError, TypeError, ValueError) as exc:
        logger.warning("Leader watchlist unavailable for generic discovery: %s", exc, exc_info=True)
        return []
    people = payload.get("people", {}) if isinstance(payload, dict) else {}
    try:
        golden_policy = yaml.safe_load((_ROOT / "config" / "golden_priority.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        golden_policy = {}
    golden_people = {str(name).strip().casefold() for name in golden_policy.get("people", [])}
    discovery_policy = golden_policy.get("discovery", {}) if isinstance(golden_policy, dict) else {}
    topical_terms = discovery_policy.get("topical_terms", []) if isinstance(discovery_policy, dict) else []
    topical_terms = [str(term).strip() for term in topical_terms if str(term).strip()]
    golden_topic_query = " OR ".join(f'"{term}"' for term in topical_terms)
    try:
        golden_cutoff = datetime.strptime(str(golden_policy.get("effective_from") or "2026-12-10"), "%Y-%m-%d").date()
        golden_after = (golden_cutoff - timedelta(days=1)).isoformat()
    except ValueError:
        golden_after = "2026-12-09"
    rows = []
    if isinstance(people, dict):
        for group, cfg in people.items():
            if not isinstance(cfg, dict):
                continue
            group_priority = int(cfg.get("priority", 0) or 0)
            group_name = str(group).strip().casefold()
            if "mind" in group_name or "consciousness" in group_name:
                category = "mind"
            elif any(term in group_name for term in ("future", "philosophy", "society", "safety")):
                category = "future"
            elif any(term in group_name for term in ("bio", "quantum", "genetic")):
                category = "bio"
            else:
                category = "ai"
            for raw_name in cfg.get("names", []) or []:
                name = str(raw_name).strip()
                if not name:
                    continue
                # Person identity is coverage metadata, never an editorial score.
                voice_query = (
                    f'"{name}" (interview OR podcast OR keynote OR speech OR lecture OR '
                    f'"in conversation" OR transcript OR fireside OR panel OR roundtable OR debate OR "Q&A") '
                    f'(AI OR AGI OR "artificial intelligence" OR technology OR science OR future OR consciousness OR cognition OR "philosophy of mind" OR "cognitive science" OR neuroscience OR sentience OR qualia OR "philosophy of science" OR quantum OR biotechnology)'
                )
                social_query = (
                    f'"{name}" (tweet OR tweets OR post OR posted OR writes OR wrote OR statement OR '
                    f'thread OR opinion OR essay OR predicts OR argues OR blog OR "blog post" OR newsletter OR Substack OR "op-ed" OR column OR testimony OR "open letter" OR memo OR "press conference" OR remarks OR authored OR LinkedIn OR Twitter OR "X post" OR x.com OR twitter.com) '
                    f'(AI OR AGI OR "artificial intelligence" OR technology OR science OR future OR consciousness OR cognition OR "philosophy of mind" OR "cognitive science" OR neuroscience OR sentience OR qualia OR "existential risk" OR quantum OR biotechnology)'
                )
                activity_query = (
                    f'"{name}" (AI OR AGI OR "artificial intelligence" OR technology OR science OR future OR compute OR chips OR energy OR electricity OR power OR grid OR consciousness OR cognition OR "philosophy of mind" OR quantum OR biotechnology OR neuroscience) '
                    f'(launch OR announces OR announced OR acquisition OR research OR policy OR regulation OR '
                    f'forecast OR prediction OR investment OR product OR model OR platform OR partnership OR electricity OR "power demand" OR "data center" OR infrastructure)'
                )
                if name.casefold() in golden_people and golden_topic_query:
                    topic_clause = f"({golden_topic_query})"
                    voice_query = voice_query.rsplit(" (", 1)[0] + f" {topic_clause}"
                    social_query = social_query.rsplit(" (", 1)[0] + f" {topic_clause}"
                    activity_tail = activity_query.split(") ", 1)[1]
                    activity_query = f'"{name}" {topic_clause} {activity_tail}'
                if name.casefold() in golden_people:
                    date_filter = f" after:{golden_after}"
                    voice_query += date_filter
                    social_query += date_filter
                    activity_query += date_filter
                common = {
                    "watch_person": name,
                    "category": category,
                    "tier": 1,
                    "leader_discovery": True,
                    "curated_discovery": True,
                    "leader_priority": group_priority,
                    "leader_query_priority": 0,
                }
                rows.append({
                    **common,
                    "query": voice_query,
                    "content_type": "interview",
                    "leader_format": "voice",
                })
                rows.append({
                    **common,
                    "query": social_query,
                    "content_type": "social_post",
                    "leader_format": "social_post",
                })
                rows.append({
                    **common,
                    "query": activity_query,
                    "content_type": "leader_signal",
                    "leader_format": "activity",
                })
    return rows

def _merge_queries(queries):
    merged = list(queries or [])
    seen = {str(q.get("query") or "").strip().lower() for q in merged if isinstance(q, dict)}
    for query in _load_supplemental_queries() + _load_watchlist_people_queries():
        key = str(query.get("query") or "").strip().lower()
        if key and key not in seen and not is_excluded_source_text(query.get("query")):
            merged.append(query)
            seen.add(key)
    # In leader mode, discovery breadth is more valuable than letting several
    # query variants for the same person crowd out other watched experts.
    leader_queries = [q for q in merged if str(q.get("watch_person") or "").strip()]
    generic_queries = [q for q in merged if not str(q.get("watch_person") or "").strip()]
    if not leader_queries:
        return merged
    buckets: dict[str, list[dict]] = {}
    for q in leader_queries:
        person = str(q.get("watch_person") or "").strip().casefold()
        buckets.setdefault(person, []).append(q)
    for bucket in buckets.values():
        bucket.sort(key=lambda q: (-_query_content_type_priority(q), str(q.get("query") or "").casefold()))
    ordered: list[dict] = []
    # First pass: one strongest query per person, maximizing person coverage.
    people = sorted(buckets)
    for person in people:
        if buckets[person]:
            ordered.append(buckets[person].pop(0))
    # Second pass: additional variants for the highest-priority people.
    remaining = [q for bucket in buckets.values() for q in bucket]
    remaining.sort(key=lambda q: (-_query_content_type_priority(q), str(q.get("watch_person") or "").casefold(), str(q.get("query") or "").casefold()))
    ordered.extend(remaining)
    return ordered + generic_queries


def _expand_leader_signal_queries(queries):
    """Guarantee per-person voice and direct-post coverage before secondary variants."""
    raw = list(queries or [])
    people: dict[str, list[dict]] = {}
    non_people: list[dict] = []
    for q in raw:
        person = str(q.get("watch_person") or "").strip()
        if person:
            people.setdefault(person.casefold(), []).append(q)
        else:
            non_people.append(q)

    voice_types = {"interview", "podcast", "talk", "conversation", "lecture", "keynote"}
    social_types = {"social_post", "direct_statement", "tweet", "thread"}
    ordered: list[dict] = []
    secondary: list[dict] = []
    for person_key in sorted(people):
        bucket = people[person_key]
        bucket.sort(
            key=lambda q: (
                0 if str(q.get("leader_format") or "").casefold() == "voice" else
                1 if str(q.get("content_type") or "").casefold() in voice_types else
                2 if str(q.get("leader_format") or "").casefold() == "social_post" else
                3 if str(q.get("content_type") or "").casefold() in social_types else
                4,
                -_query_content_type_priority(q),
                str(q.get("query") or "").casefold(),
            )
        )
        voice_source = next(
            (q for q in bucket if str(q.get("leader_format") or "").casefold() == "voice"),
            None,
        )
        if voice_source is None:
            voice_source = next(
                (q for q in bucket if str(q.get("content_type") or "").strip().casefold() in voice_types),
                bucket[0],
            )
        person = str(voice_source.get("watch_person") or "").strip()
        primary = dict(voice_source)
        if str(voice_source.get("leader_format") or "").casefold() != "voice":
            # A narrow legacy "interview" query is not sufficient by itself.
            # Broaden it to cover podcasts, keynotes, talks, lectures, and transcripts.
            primary["query"] = (
                f'"{person}" (interview OR podcast OR keynote OR speech OR lecture OR '
                f'"in conversation" OR transcript OR fireside OR "Q&A") '
                f'(AI OR AGI OR "artificial intelligence" OR technology OR science OR future OR consciousness OR cognition OR "philosophy of mind" OR "cognitive science" OR neuroscience OR sentience OR qualia OR "existential risk" OR quantum OR biotechnology)'
            )
            primary["content_type"] = "interview"
            primary["leader_format"] = "voice"

        social_source = next(
            (q for q in bucket if str(q.get("leader_format") or "").casefold() == "social_post"
             or str(q.get("content_type") or "").strip().casefold() in social_types),
            None,
        )
        if social_source is None:
            signal_terms = " OR ".join(_LEADER_SOCIAL_SIGNAL_TERMS)
            social = dict(primary)
            social["query"] = (
                f'"{person}" ({signal_terms}) '
                f'(AI OR AGI OR "artificial intelligence" OR technology OR science OR future OR consciousness OR cognition OR "philosophy of mind" OR "cognitive science" OR neuroscience OR sentience OR qualia OR "existential risk" OR quantum OR biotechnology)'
            )
            social["content_type"] = "social_post"
            social["leader_format"] = "social_post"
        else:
            social = dict(social_source)

        activity_source = next(
            (q for q in bucket if str(q.get("leader_format") or "").casefold() == "activity"),
            None,
        )
        if activity_source is None:
            activity = dict(primary)
            activity["query"] = (
                f'"{person}" (AI OR AGI OR "artificial intelligence" OR technology OR science OR future) '
                f'(launch OR announces OR acquisition OR research OR policy OR forecast OR investment OR product OR model)'
            )
            activity["content_type"] = "leader_signal"
            activity["leader_format"] = "activity"
        else:
            activity = dict(activity_source)
        primary["leader_discovery"] = social["leader_discovery"] = activity["leader_discovery"] = True
        primary["curated_discovery"] = social["curated_discovery"] = activity["curated_discovery"] = True
        ordered.extend((primary, social, activity))
        used_ids = {id(voice_source)}
        if social_source is not None:
            used_ids.add(id(social_source))
        if activity_source is not None:
            used_ids.add(id(activity_source))
        used_queries = {
            str(primary.get("query") or "").strip().casefold(),
            str(social.get("query") or "").strip().casefold(),
            str(activity.get("query") or "").strip().casefold(),
        }
        secondary.extend(
            q for q in bucket
            if id(q) not in used_ids and str(q.get("query") or "").strip().casefold() not in used_queries
        )

    secondary.sort(
        key=lambda q: (
            -_query_content_type_priority(q),
            str(q.get("watch_person") or "").casefold(),
            str(q.get("query") or "").casefold(),
        )
    )
    # Preserve high-value general discovery streams before secondary variants.
    # Every watched person already has voice, direct-post and activity coverage;
    # repeating person queries must not crowd out product releases or strategic
    # compute/energy statements when the bounded network-query budget is reached.
    non_people.sort(
        key=lambda q: (
            -_query_content_type_priority(q),
            -int(bool(q.get("curated_discovery") or q.get("preferred_source") or str(q.get("query") or "").strip().casefold().startswith("site:"))),
            -int(str(q.get("category") or "").strip().casefold() == "ai"),
            str(q.get("query") or "").casefold(),
        )
    )
    expanded = ordered + non_people + secondary
    return expanded[:_MAX_LEADER_SIGNAL_QUERIES]

def classify_leader_signal(
    title, summary, watch_person="", *, query_context="", content_type="",
    source_domain="", source_author="",
):
    """Classify leader material without treating a query label as authorship evidence."""
    text = f"{title} {summary}".casefold()
    query_text = str(query_context or "").casefold()
    ctype = str(content_type or "").strip().casefold()
    interview = any(term in text for term in _LEADER_INTERVIEW_EVIDENCE_TERMS)
    activity = any(term in text for term in _LEADER_ACTIVITY_EVIDENCE_TERMS)
    analytical = any(term in text for term in _LEADER_ANALYTICAL_SIGNAL_TERMS)
    context = any(term in text for term in _LEADER_SIGNAL_CONTEXT_TERMS)
    person_signal = bool(watch_person and _author_matches_watch_person(text, watch_person))
    query_person_signal = bool(watch_person and _normalized_name(watch_person) in _normalized_name(query_text))
    query_context_signal = any(term in query_text for term in _LEADER_SIGNAL_CONTEXT_TERMS)
    technology_context = _contains_any_phrase(text, _LEADER_STRONG_CONTEXT_TERMS)
    query_technology_context = _contains_any_phrase(query_text, _LEADER_STRONG_CONTEXT_TERMS)
    substantive_analysis = bool(analytical and context)
    social_query = ctype in {"social_post", "direct_statement", "tweet", "thread"}
    domain = str(source_domain or "").casefold().split(":", 1)[0].removeprefix("www.")
    author_match = _author_matches_watch_person(source_author, watch_person)
    direct_post_signal = bool(social_query and domain in _PRIMARY_SOCIAL_DOMAINS and author_match)
    primary_authored_statement = bool(social_query and domain and author_match)
    reported_statement_signal = bool(
        social_query
        and any(marker in text for marker in _REPORTED_STATEMENT_MARKERS)
        and (person_signal or author_match)
        and not (direct_post_signal or primary_authored_statement)
    )
    # A query may identify a likely interview format, but it cannot prove that
    # a post was authored by the watched person. Direct posts require a primary
    # social host plus a matching author/byline. Secondary reporting is kept as
    # a distinct, explicitly attributed content type.
    query_format_signal = (
        ctype in {"interview", "podcast", "talk", "keynote", "conversation", "lecture"}
        or social_query
        or direct_post_signal
        or reported_statement_signal
        or primary_authored_statement
    )
    accepted_by_watch_query = bool(
        query_person_signal
        and query_technology_context
        and (interview or activity or substantive_analysis or query_format_signal)
    )
    accepted = bool(((interview or activity or substantive_analysis) and technology_context) or accepted_by_watch_query)
    return {
        "accepted": accepted,
        "interview": interview,
        "direct_post": direct_post_signal,
        "reported_statement": reported_statement_signal,
        "primary_authored_statement": primary_authored_statement,
        "statement_author_match": author_match,
        "activity": activity,
        "analytical": analytical,
        "context": context,
        "person_signal": person_signal,
        "query_person_signal": query_person_signal,
        "query_context_signal": query_context_signal,
        "technology_context": technology_context,
        "query_technology_context": query_technology_context,
    }


def _has_leader_signal_evidence(title, summary):
    return classify_leader_signal(title, summary)["accepted"]


def _collect_query(q, cutoff):
    query_text = str(q.get("query", ""))
    if is_excluded_source_text(query_text):
        print(f"[Discovery Exclusion] skipped Google News query targeting excluded source: {query_text}", flush=True); return q, [], None
    encoded_query = urllib.parse.quote(query_text); url = f"https://news.google.com/rss/search?q={encoded_query}&hl=en-US&gl=US&ceid=US:en"
    try: feed = _parse_feed(url)
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
        logger.warning("Google News query collection failed for %s: %s", query_text, exc, exc_info=True)
        return q, [], exc
    results = []
    for entry in feed.entries[:15]:
        published = entry.get("published_parsed"); published_str = ""
        if published:
            published_ts = calendar.timegm(published)
            if published_ts < cutoff: continue
            published_str = datetime.fromtimestamp(published_ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
        title = entry.get("title", ""); summary = entry.get("summary", ""); link = entry.get("link", "")
        source_obj = entry.get("source", {}) if hasattr(entry, "get") else {}
        source_title = source_obj.get("title", "Google News") if hasattr(source_obj, "get") else "Google News"
        source_href = source_obj.get("href", "") if hasattr(source_obj, "get") else ""
        if is_excluded_source_url(link) or is_excluded_source_text(source_title) or is_excluded_source_text(title): continue
        source_domain = urllib.parse.urlsplit(source_href).netloc.lower() if source_href else ""
        author = str(entry.get("author") or "").strip()
        author_detail = entry.get("author_detail") or {}
        if isinstance(author_detail, dict):
            author = author or str(author_detail.get("name") or "").strip()
        authors = entry.get("authors") or []
        if not author and isinstance(authors, list):
            author = ", ".join(
                str(row.get("name") or "").strip()
                for row in authors if isinstance(row, dict) and row.get("name")
            )
        watch_person = str(q.get("watch_person", "") or "").strip(); is_leader_watch = bool(watch_person)
        classification = classify_leader_signal(
            title, summary, watch_person, query_context=query_text,
            content_type=q.get("content_type", "news"),
            source_domain=source_domain, source_author=author,
        ) if q.get("leader_discovery") else None
        if q.get("leader_discovery") and not (classification and classification.get("accepted")):
            print(f"[Leader Discovery Filter] dropped weak signal title={str(title)[:100]}", flush=True); continue
        direct_post_verified = bool(classification and classification.get("direct_post"))
        primary_statement_verified = bool(classification and classification.get("primary_authored_statement"))
        reported_statement_verified = bool(classification and classification.get("reported_statement"))
        statement_origin = "direct" if (direct_post_verified or primary_statement_verified) else ("reported" if reported_statement_verified else "")
        effective_tier = 1 if direct_post_verified else resolve_google_news_tier(source_title, source_href or link)
        content_type = str(q.get("content_type", "news") or "news")
        # Secondary Google News articles must not inherit an "interview" label
        # solely from the discovery query metadata.
        if content_type.casefold() == "interview":
            if reported_statement_verified:
                content_type = "reported_statement"
            elif is_leader_watch:
                content_type = "leader_signal"
            else:
                content_type = "news"
        if str(q.get("leader_format") or "").casefold() == "social_post":
            if direct_post_verified:
                content_type = "social_post"
            elif reported_statement_verified:
                content_type = "reported_statement"
            elif primary_statement_verified:
                content_type = "direct_statement"
            else:
                # Keep the watch signal for ordinary editorial review, but do
                # not give it a Golden statement type without author evidence.
                content_type = "leader_signal"
        results.append({
            "title": title, "link": link, "summary": summary,
            "source": f"Google News ({source_title})", "source_name": source_title,
            "source_domain": source_domain, "source_author": author,
            "category": q["category"], "published": published_str,
            "is_trending_query": True, "source_tier": effective_tier,
            "discovery_query_tier": q.get("tier", 3), "source_type": "news_aggregator",
            "content_type": content_type, "official": False,
            "preferred_source": str(q.get("preferred_source") or "").strip(),
            "curated_discovery": _is_strong_curated_query(q), "discovery_query": query_text,
            "watch_person": watch_person, "leader": watch_person,
            "is_leader_watch": is_leader_watch, "leader_watch_protected": is_leader_watch,
            "leader_signal_classification": classification,
            "leader_format": str(q.get("leader_format") or ""),
            "direct_post_verified": direct_post_verified,
            "primary_statement_verified": primary_statement_verified,
            "reported_statement_verified": reported_statement_verified,
            "statement_origin": statement_origin,
            "leader_activity_signal": bool(classification and classification.get("accepted") and (
                classification.get("activity") or classification.get("interview")
                or classification.get("direct_post") or classification.get("reported_statement")
                or classification.get("analytical")
            )),
            "_ai_link": True if is_leader_watch else None,
        })
    return q, results, None

_SERIAL_FETCH_BUDGET_SECONDS = 90


def fetch_google_news_items(queries, max_age_hours=36, max_workers=None, inter_query_delay=0.0, max_seconds=None):
    cutoff = time.time() - (max_age_hours * 3600); results = []; queries = _merge_queries(queries)
    if not queries: return results
    leader_query_mode = any(str(q.get("watch_person") or "").strip() for q in queries)
    if leader_query_mode:
        original_count = len(queries); queries = _expand_leader_signal_queries(queries); added = len(queries) - original_count
        print(f"[Leader Discovery Expansion] original={original_count} expanded={len(queries)} companion={added}", flush=True)
    workers = min(max_workers or _MAX_WORKERS, max(1, len(queries)))
    if leader_query_mode and workers > 1:
        print(f"[Leader Discovery Parallel] workers={workers}", flush=True)
    budget_seconds = _SERIAL_FETCH_BUDGET_SECONDS if max_seconds is None else max_seconds
    if workers == 1:
        consecutive_failures = 0; deadline = time.monotonic() + budget_seconds
        for q in queries:
            if time.monotonic() >= deadline: break
            collected_q, items, error = _collect_query(q, cutoff)
            if error:
                consecutive_failures += 1; print(f"[WARN] خطا در خواندن Google News برای «{collected_q.get('query','') }»: {error}", flush=True)
                if consecutive_failures >= _CIRCUIT_BREAK_AFTER: break
            else:
                consecutive_failures = 0; results.extend(items)
            if inter_query_delay: time.sleep(inter_query_delay)
        return results
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(_collect_query, q, cutoff) for q in queries]
        for future in as_completed(futures):
            q, items, error = future.result()
            if error: print(f"[WARN] خطا در خواندن Google News برای «{q.get('query','') }»: {error}", flush=True); continue
            results.extend(items)
    return results
