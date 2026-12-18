from src.protected_editorial_lane import (
    SPECIAL_MAX_PER_PERIOD,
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
    assert SPECIAL_MAX_PER_PERIOD == 3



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
