from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_DIR = ROOT / ".github" / "workflows"
WORKFLOW_NAMES = (
    "run.yml",
    "e2e-education-once.yml",
    "education-pilot-preview.yml",
    "litellm-router-pilot.yml",
)


def test_optional_provider_credentials_are_never_passed_without_free_confirmation():
    for name in WORKFLOW_NAMES:
        workflow = (WORKFLOW_DIR / name).read_text(encoding="utf-8")
        for line in workflow.splitlines():
            if "KIRAAI_API_KEY:" in line:
                assert "KIRAAI_FREE_TRIAL_CONFIRMED == '1'" in line
            if "NARAROUTER_API_KEY:" in line:
                assert "NARAROUTER_FREE_TIER_CONFIRMED == '1'" in line
            if "GROQ_API_KEY:" in line:
                assert "GROQ_FREE_TIER_CONFIRMED == '1'" in line
            if "CEREBRAS_API_KEY:" in line:
                assert "CEREBRAS_FREE_TIER_CONFIRMED == '1'" in line


def test_kira_registry_and_pilot_only_admit_kira_owned_free_model():
    registry = (ROOT / "config" / "free_model_registry.yaml").read_text(encoding="utf-8")
    pilot = (ROOT / "src" / "litellm_router_pilot.py").read_text(encoding="utf-8")
    probe = (ROOT / "scripts" / "litellm_router_pilot.py").read_text(encoding="utf-8")
    assert "id: kira-mini-1.0" in registry
    assert "minimax-m3-free" not in registry
    assert "qwen3.8-max-free" not in registry
    assert "openai/kira-mini-1.0" in pilot
    assert "openai/minimax-m3-free" not in pilot
    assert "openai/kira-mini-1.0" in probe
    assert "openai/minimax-m3-free" not in probe


def test_education_workflows_do_not_enable_huggingface_paid_or_monthly_credit_fallback():
    e2e = (WORKFLOW_DIR / "e2e-education-once.yml").read_text(encoding="utf-8")
    preview = (WORKFLOW_DIR / "education-pilot-preview.yml").read_text(encoding="utf-8")
    assert "RADAR_ENABLE_HF_FALLBACK: 1" not in e2e
    assert "HF_TOKEN:" not in e2e
    assert "HF_TOKEN:" not in preview
