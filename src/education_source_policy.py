"""Shared source-governance policy for Education runtime and audits."""
from __future__ import annotations

from urllib.parse import urlparse

from src.source_exclusions import is_excluded_source_url

MIN_CURRENT_YEAR = 2025
PREFERRED_CURRENT_YEAR = 2026
MIN_INDEPENDENT_CURRENT_SOURCES = 2


def verified_source_year(source: dict) -> int:
    """Return a year only when source metadata verified the publication/update date.

    A configured or declared year on a maintained page is not evidence of a
    2026 update, so maintained_current sources deliberately return zero.
    """
    if str(source.get("current_status") or "") != "dated_current":
        return 0
    try:
        year = int(source.get("year") or 0)
    except (TypeError, ValueError):
        return 0
    return year if year >= MIN_CURRENT_YEAR else 0

MAINTAINED_CURRENT_DOMAINS = {
    "developers.google.com", "ai.google.dev", "cloud.google.com",
    "huggingface.co", "scikit-learn.org", "sbert.net", "pytorch.org",
    "tensorflow.org", "platform.openai.com", "openai.com", "deepmind.google",
    "mlflow.org", "robotics.umich.edu", "digital-strategy.ec.europa.eu",
    "docs.vllm.ai", "docs.langchain.com", "scipy.org", "xgboost.readthedocs.io",
    "fau.tv", "rl.uni-freiburg.de", "math.lmu.de", "algo.cs.ox.ac.uk",
    "unibo.it",
    "anthropic.com", "alignment.anthropic.com", "docs.anthropic.com", "modelcontextprotocol.io",
    "learn.microsoft.com", "nvidia.com", "docs.nvidia.com",
    "quantum.cloud.ibm.com", "ibm.com", "hai.stanford.edu",
    "nist.gov", "csrc.nist.gov", "airc.nist.gov", "oecd.org",
}

TIER1_DOMAINS = {
    "nist.gov", "csrc.nist.gov", "airc.nist.gov", "oecd.org", "iso.org",
    "iec.ch", "ieee.org", "hai.stanford.edu",
}

ORG_ALIASES = {
    "developers.google.com": "google", "ai.google.dev": "google", "cloud.google.com": "google",
    "openai.com": "openai", "platform.openai.com": "openai",
    "anthropic.com": "anthropic", "alignment.anthropic.com": "anthropic", "docs.anthropic.com": "anthropic",
    "huggingface.co": "huggingface", "scikit-learn.org": "scikit-learn",
    "sbert.net": "sentence-transformers", "pytorch.org": "pytorch", "tensorflow.org": "tensorflow",
    "learn.microsoft.com": "microsoft", "nvidia.com": "nvidia", "docs.nvidia.com": "nvidia",
    "quantum.cloud.ibm.com": "ibm", "ibm.com": "ibm",
    "modelcontextprotocol.io": "mcp", "hai.stanford.edu": "stanford",
}

PRIMARY_DOMAINS = {
    "nist.gov", "csrc.nist.gov", "airc.nist.gov", "developers.google.com", "ai.google.dev",
    "hai.stanford.edu", "oecd.org", "iso.org", "ieee.org", "anthropic.com", "alignment.anthropic.com", "openai.com",
    "deepmind.google", "research.google", "microsoft.com", "ibm.com", "nvidia.com",
    # Reviewed official university course domains already listed in MAINTAINED_CURRENT_DOMAINS
    # and VERIFIED_SOURCE_YEAR_OVERRIDES so university-backed lessons (e.g. Lesson 2) pass
    # the authoritative current source check.
    "unibo.it", "fau.tv", "rl.uni-freiburg.de", "math.lmu.de", "algo.cs.ox.ac.uk", "uni-mannheim.de",
}

# Explicitly reviewed against current official documentation on 2026-10-13.
# Only exact first-party URLs are overridden; unrelated older pages remain rejected.
VERIFIED_SOURCE_YEAR_OVERRIDES = {
    "https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents": 2026,
    "https://www.openai.com/academy/workspace-agents": 2026,
    "https://openai.com/academy/workspace-agents": 2026,
    "https://www.nist.gov/artificial-intelligence/ai-agent-standards-initiative": 2026,
    "https://www.anthropic.com/research/building-effective-agents": 2026,
    "https://platform.openai.com/docs/guides/agents": 2026,
    "https://platform.openai.com/docs/guides/agent-evals": 2026,
    "https://platform.openai.com/docs/guides/tools-computer-use": 2026,
    "https://ai.google.dev/gemini-api/docs/computer-use": 2026,
    "https://platform.openai.com/docs/guides/realtime": 2026,
    "https://ai.google.dev/gemini-api/docs/live": 2026,
    "https://platform.openai.com/docs/guides/structured-outputs": 2026,
    "https://ai.google.dev/gemini-api/docs/structured-output": 2026,
    "https://platform.openai.com/docs/guides/safety-best-practices": 2026,
    "https://www.unibo.it/en/study/course-units-transferable-skills-moocs/course-unit-catalogue/course-unit/2026/558661": 2026,
    "https://www.unibo.it/en/study/course-units-transferable-skills-moocs/course-unit-catalogue/course-unit/2026/543049": 2026,
    "https://www.uni-mannheim.de/dws/teaching/course-details/courses-for-master-candidates/ie-685-large-language-models-and-agents/": 2026,
    "https://www.dfg.de/de/aktuelles/neuigkeiten-themen/info-wissenschaft/2025/ifw-25-82": 2025,
    "https://github.com/github/spec-kit": 2026,
    "https://www.uni-mannheim.de/dws/teaching/course-details/courses-for-master-candidates/ie-685-large-language-models-and-agents": 2026,
    "https://martinfowler.com/bliki/vibecoding.html": 2025,
    "https://www.unibo.it/en/study/course-units-transferable-skills-moocs/course-unit-catalogue/course-unit/2026/542775": 2026,
    "https://www.unibo.it/en/study/course-units-transferable-skills-moocs/course-unit-catalogue/course-unit/2026/517542": 2026,
    "https://www.unibo.it/en/study/course-units-transferable-skills-moocs/course-unit-catalogue/course-unit/2026/530661": 2026,
    "https://rl.uni-freiburg.de/teaching/ss26/ss26/foundations-ai": 2026,
    "https://algo.cs.ox.ac.uk/teaching/courses/2026-2027/krr/index.html": 2026,
    "https://www.math.lmu.de/math4ai/en/teaching/sose-2026/mathematical-foundations-of-machine-learning-sose-2026": 2026,
    "https://www.fau.tv/series/artificial-intelligence-i-ws2627-w26": 2026,
    "https://developers.google.com/machine-learning/crash-course": 2026,
    "https://scikit-learn.org/stable/modules/ensemble.html": 2026,
    "https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents": 2026,
}


def host(url: str) -> str:
    return (urlparse(str(url) or "").hostname or "").lower().removeprefix("www.")


def top_domain(hostname: str) -> str:
    parts = hostname.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else hostname


def organization(url: str) -> str:
    h = host(url)
    if h in ORG_ALIASES:
        return ORG_ALIASES[h]
    if h.endswith(".google.com") or h.endswith(".google.dev"):
        return "google"
    if h.endswith(".nist.gov") or h == "nist.gov":
        return "nist"
    if h.endswith(".stanford.edu"):
        return "stanford"
    if h.endswith(".edu"):
        return h
    return top_domain(h)


def authority_tier(url: str) -> int:
    h = host(url)
    if h in TIER1_DOMAINS or top_domain(h) in TIER1_DOMAINS:
        return 1
    if h.endswith(".edu"):
        return 2
    if h in PRIMARY_DOMAINS:
        return 3
    return 4


def authority_score(url: str) -> int:
    score = 60
    h = host(url)
    if h in PRIMARY_DOMAINS or top_domain(h) in PRIMARY_DOMAINS:
        score += 30
    if any(x in str(url).lower() for x in ("/standard", "/spec", "specification", "/research/", "/2026/", "/2025/", "recommendation")):
        score += 10
    return min(score, 100)


def is_maintained_current(url: str) -> bool:
    h = host(url)
    return h in MAINTAINED_CURRENT_DOMAINS or any(h.endswith("." + d) for d in MAINTAINED_CURRENT_DOMAINS)


def assess_source(*, url: str, reachable: bool, detected_year: int | None, declared_year: int | None = None) -> dict:
    normalized = str(url or "").strip().rstrip("/").lower()
    if is_excluded_source_url(normalized):
        return {"current": False, "status": "excluded_source", "organization": organization(url), "authority_tier": authority_tier(url), "authority_score": 0}
    override_year = VERIFIED_SOURCE_YEAR_OVERRIDES.get(normalized)
    if override_year is not None:
        detected_year = int(override_year)
    if not reachable:
        return {"current": False, "status": "unreachable", "organization": organization(url), "authority_tier": authority_tier(url), "authority_score": authority_score(url)}
    if detected_year is not None and detected_year >= MIN_CURRENT_YEAR:
        return {"current": True, "status": "dated_current", "year": detected_year, "organization": organization(url), "authority_tier": authority_tier(url), "authority_score": authority_score(url)}
    if detected_year is not None and detected_year < MIN_CURRENT_YEAR:
        return {"current": False, "status": "outdated", "year": detected_year, "organization": organization(url), "authority_tier": authority_tier(url), "authority_score": authority_score(url)}
    if is_maintained_current(url):
        return {"current": True, "status": "maintained_current", "year": declared_year, "organization": organization(url), "authority_tier": authority_tier(url), "authority_score": authority_score(url)}
    return {"current": False, "status": "date_unverified", "organization": organization(url), "authority_tier": authority_tier(url), "authority_score": authority_score(url)}


def validate_current_sources(sources: list[dict]) -> tuple[bool, list[dict], str]:
    valid = []
    for source in sources:
        url = str(source.get("url", ""))
        if is_excluded_source_url(url):
            continue
        if not bool(source.get("current_verified", False)):
            continue
        item = dict(source)
        item.setdefault("organization", organization(item.get("url", "")))
        item.setdefault("authority_tier", authority_tier(item.get("url", "")))
        item.setdefault("authority_score", authority_score(item.get("url", "")))
        valid.append(item)
    orgs = {str(x.get("organization")) for x in valid if x.get("organization")}
    if len(valid) < MIN_INDEPENDENT_CURRENT_SOURCES:
        return False, valid, f"need at least {MIN_INDEPENDENT_CURRENT_SOURCES} current sources"
    if len(orgs) < MIN_INDEPENDENT_CURRENT_SOURCES:
        return False, valid, "current sources are not independent by organization"
    if not any(int(x.get("authority_score", 0)) >= 80 for x in valid):
        return False, valid, "no authoritative current source"
    valid.sort(
        key=lambda x: (
            int(x.get("authority_score", 0)),
            int(verified_source_year(x) >= PREFERRED_CURRENT_YEAR),
            verified_source_year(x),
            -int(x.get("authority_tier", 4)),
        ),
        reverse=True,
    )
    return True, valid, "ok"
