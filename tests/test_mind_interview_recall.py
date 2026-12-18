from src.protected_editorial_lane import (
    SPECIAL_MAX_PER_PERIOD,
    choose_additive_candidates,
    is_mind_ideas_voices_candidate,
    mind_ideas_voices_score,
)


def test_podcast_conversation_recall():
    item = {
        "title": "Podcast: a conversation about AI consciousness",
        "summary": "A deep discussion with a researcher",
        "content_type": "video",
        "source_type": "podcast",
        "source": "Specialist Podcast",
        "source_tier": 1,
        "category": "mind",
    }
    before = mind_ideas_voices_score(item)
    assert is_mind_ideas_voices_candidate(item)
    assert mind_ideas_voices_score(item) == before


def test_mind_cap_unchanged():
    assert SPECIAL_MAX_PER_PERIOD == 2



def test_subjective_experience_and_singularity_are_mind_ideas_voice_signals():
    subjective = {
        "title": "Subjective experience and phenomenal consciousness in AI systems",
        "summary": "A discussion of first-person experience and machine consciousness.",
        "mission_area": "mind_cognition",
        "content_type": "talk",
        "source": "Institute of Art and Ideas",
        "source_tier": 1,
    }
    singularity = {
        "title": "The technological singularity and recursive self-improvement",
        "summary": "A conversation about AI superintelligence and the future of intelligence.",
        "mission_area": "future_governance",
        "content_type": "interview",
        "source": "Specialist Podcast",
        "source_tier": 1,
    }
    assert is_mind_ideas_voices_candidate(subjective)
    assert is_mind_ideas_voices_candidate(singularity)
    assert mind_ideas_voices_score(subjective) >= 50.0
    assert mind_ideas_voices_score(singularity) >= 50.0


def test_jason_silva_style_ai_future_conversation_is_recognized():
    item = {
        "title": "Jason Silva on AI, consciousness and the technological singularity",
        "summary": "A philosophical conversation about superintelligence, subjective experience and human-AI coevolution.",
        "mission_area": "future_governance",
        "content_type": "interview",
        "person_name": "Jason Silva",
        "source": "Specialist Podcast",
        "source_tier": 1,
    }
    assert is_mind_ideas_voices_candidate(item)
    assert mind_ideas_voices_score(item) >= 50.0



def test_verified_google_news_transport_does_not_hide_reputable_mind_publisher():
    item = {
        "title": "AI consciousness and the future of subjective experience",
        "summary": "A philosophical discussion of machine consciousness and the future of intelligence.",
        "mission_area": "mind_cognition",
        "content_type": "talk",
        "source": "Google News (Institute of Art and Ideas)",
        "source_name": "Institute of Art and Ideas",
        "source_domain": "https://iai.tv/",
        "source_type": "news_aggregator",
        "source_tier": 3,
    }
    assert is_mind_ideas_voices_candidate(item)


def test_unknown_google_news_transport_is_not_trusted_as_a_publisher():
    item = {
        "title": "AI consciousness and subjective experience",
        "summary": "A discussion of machine consciousness.",
        "mission_area": "mind_cognition",
        "content_type": "talk",
        "source": "Google News (Unknown Blog)",
        "source_name": "Unknown Blog",
        "source_domain": "https://unknown.example/",
        "source_type": "news_aggregator",
        "source_tier": 3,
    }
    assert not is_mind_ideas_voices_candidate(item)


def test_mind_lane_breaks_equal_score_ties_in_favor_of_newer_content():
    older = {
        "title": "AI consciousness and subjective experience — older edition",
        "summary": "A specialist conversation about machine consciousness.",
        "mission_area": "mind_cognition",
        "content_type": "talk",
        "source_type": "specialist",
        "source_tier": 1,
        "published": "2026-09-01T10:00:00Z",
    }
    newer = {
        **older,
        "title": "AI consciousness and subjective experience — newer edition",
        "published": "2026-09-20T10:00:00Z",
    }
    selected = choose_additive_candidates([older, newer], existing_ids=set(), max_items=1)
    assert selected and selected[0]["title"] == newer["title"]
