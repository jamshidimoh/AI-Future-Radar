"""Regression tests for Phase 9: registry refresh quarantine preservation, TED filter, and cleanup."""
from __future__ import annotations

from pathlib import Path

from scripts import refresh_free_model_registry as refresh_mod
from scripts import update_free_model_registry as updater_mod
from src.fetch_youtube import _is_low_signal_video

ROOT = Path(__file__).resolve().parents[1]


def test_apply_live_capabilities_preserves_explicit_response_format_false():
    model = {
        "id": "nvidia/nemotron-3.5-super-vl:free",
        "json_capable": True,
        "response_format": False,
    }
    live = {
        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
        "supported_parameters": ["response_format", "temperature"],
    }
    refresh_mod._apply_live_capabilities(model, live)
    assert model["response_format"] is False
    assert model["chat_capable"] is True
    assert model["json_capable"] is True


def test_updater_preserves_quarantined_response_format_false(monkeypatch, tmp_path):
    reg_file = tmp_path / "free_model_registry.yaml"
    reg_file.write_text(
        """registry:
  providers:
    - family: openrouter
      models:
        - id: nvidia/nemotron-3.5-super-vl:free
          free: true
          chat_capable: true
          json_capable: true
          response_format: false
          base_quality: 68
          task_fit: 65
          priority: 400
""",
        encoding="utf-8",
    )

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "data": [
                    {
                        "id": "nvidia/nemotron-3.5-super-vl:free",
                        "name": "Nemotron 3.5 Super VL",
                        "pricing": {"prompt": "0", "completion": "0"},
                        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                        "supported_parameters": ["response_format"],
                        "context_length": 131072,
                    }
                ]
            }

    monkeypatch.setattr(updater_mod, "REGISTRY", reg_file)
    monkeypatch.setattr(updater_mod.requests, "get", lambda *a, **kw: FakeResp())
    updater_mod.refresh()

    import yaml

    saved = yaml.safe_load(reg_file.read_text(encoding="utf-8"))
    row = saved["registry"]["providers"][0]["models"][0]
    assert row["response_format"] is False


def test_ted_general_channel_blocks_offtopic_talks():
    ted = {"name": "TED", "type": "thought_leadership"}
    assert _is_low_signal_video("How to be a better parent: Parenting tips", "Raising kids well", ted) is True
    assert _is_low_signal_video("Ghost in the Shell and nostalgic anime culture", "Pop culture essay", ted) is True
    assert _is_low_signal_video("Three secrets to healthier relationships and marriage", "Love and dating advice", ted) is True
    assert _is_low_signal_video("Why your morning routine is broken", "Simple productivity habits", ted) is True


def test_ted_general_channel_admits_ai_and_frontier_science_talks():
    ted = {"name": "TED", "type": "thought_leadership"}
    assert _is_low_signal_video("How foundation models learn to reason", "A deep dive into AI and LLM scaling", ted) is False
    assert _is_low_signal_video("Inside quantum error correction breakthroughs", "What quantum computers unlock next", ted) is False
    assert _is_low_signal_video("Brain-computer interfaces and the future of neurotechnology", "New BCI clinical trials", ted) is False
    assert _is_low_signal_video("Humanoid robotics in real-world factories", "Embodied AI and robot dexterity", ted) is False


def test_stale_trigger_files_removed():
    removed = (
        ".e2e_education_trigger",
        ".editorial_lanes_trigger",
        "data/closure_evidence_trigger.txt",
        "data/manual_production_trigger_20260920.json",
        "data/production_closure_trigger.json",
    )
    for rel in removed:
        assert not (ROOT / rel).exists(), f"Expected stale file removed: {rel}"
