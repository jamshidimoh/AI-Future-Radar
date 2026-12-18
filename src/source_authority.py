"""Deterministic publisher-authority resolution."""
from __future__ import annotations

import logging
import re
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_TIER1_DOMAIN_MARKERS = (
    "openai.com", "anthropic.com", "deepmind.google", "blog.google", "research.google",
    "hai.stanford.edu", "stanford.edu", "csail.mit.edu", "news.mit.edu", "mit.edu",
    "nature.com", "science.org", "ncsu.edu", "cmu.edu", "nvidia.com", "nist.gov", "ieee.org", "quanta.com",
    # First-party research / engineering publishers added to the Radar.
    "machinelearning.apple.com", "microsoft.com", "engineering.fb.com", "aws.amazon.com",
    # Philosophy / philosophy-of-AI authoritative reference and scholarly publisher domains.
    "plato.stanford.edu", "cambridge.org", "academic.oup.com",
)
_TIER2_DOMAIN_MARKERS = (
    "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "cnbc.com", "forbes.com",
    "technologyreview.com", "spectrum.ieee.org", "arstechnica.com", "wired.com",
    "scientificamerican.com", "newscientist.com", "businessinsider.com", "economist.com",
    "interconnects.ai", "theguardian.com", "nytimes.com", "washingtonpost.com", "ft.com",\n    "theatlantic.com", "newyorker.com", "npr.org", "pbs.org", "cbsnews.com",\n    "iai.tv", "worldsciencefestival.com", "bigthink.com", "theconversation.com",\n    "aeon.co", "edge.org",
)
_TIER1_NAME_MARKERS = (
    "openai", "anthropic", "google deepmind", "mit csail", "mit news", "stanford hai",
    "stanford university", "nature", "nist", "ieee", "quanta magazine", "carnegie mellon",
    "stanford encyclopedia of philosophy", "cambridge university press", "oxford academic",
    "microsoft research", "apple machine learning research", "engineering at meta",
    "aws machine learning blog", "nvidia developer blog",
)
_TIER2_NAME_MARKERS = (
    "reuters", "associated press", "bbc", "cnbc", "forbes", "mit technology review",
    "ieee spectrum", "ars technica", "wired", "scientific american", "new scientist",
    "business insider", "the economist", "economist", "interconnects ai", "the guardian", "new york times", "washington post",\n    "financial times", "the atlantic", "the new yorker", "npr", "pbs", "cbs news",\n    "institute of art and ideas", "world science festival", "big think",\n    "the conversation", "aeon", "edge.org",
)


def _clean(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().casefold())


def _host(url: object) -> str:
    value = _clean(url)
    if not value:
        return ""
    try:
        return urlparse(value if "://" in value else f"https://{value}").netloc.removeprefix("www.").split(":", 1)[0]
    except (ValueError, AttributeError) as exc:
        logger.warning("Could not parse source URL %s: %s", value, exc, exc_info=True)
        return ""


def _domain_match(host: str, markers: tuple[str, ...]) -> bool:
    return any(host == marker or host.endswith(f".{marker}") for marker in markers)


def _name_match(value: str, markers: tuple[str, ...]) -> bool:
    return any(marker in value for marker in markers)


def _configured_tier(value: object) -> int:
    try:
        tier = int(str(value))
    except (TypeError, ValueError):
        tier = 3
    return tier if tier >= 3 else 3


def resolve_source_tier(*, source_name: object = "", source_url: object = "", configured_tier: object = None) -> int:
    """Return effective authority tier; an unverified URL cannot inherit name authority."""
    name = _clean(source_name)
    host = _host(source_url)
    if host:
        if _domain_match(host, _TIER1_DOMAIN_MARKERS):
            return 1
        if _domain_match(host, _TIER2_DOMAIN_MARKERS):
            return 2
        return _configured_tier(configured_tier)
    if _name_match(name, _TIER1_NAME_MARKERS):
        return 1
    if _name_match(name, _TIER2_NAME_MARKERS):
        return 2
    return _configured_tier(configured_tier)


def resolve_google_news_tier(source_name: object, source_url: object = "") -> int:
    """Google News results are Tier-1/2 only when publisher identity proves it."""
    return resolve_source_tier(source_name=source_name, source_url=source_url, configured_tier=3)


__all__ = ["resolve_source_tier", "resolve_google_news_tier"]
