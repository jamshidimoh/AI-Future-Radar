from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "production-closure-gate.yml"


def test_closure_gate_does_not_certify_when_logs_are_unavailable():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "class NoRedirect" in text
    assert "GitHub log redirect did not include a Location header" in text
    assert "production evidence logs are incomplete; cannot certify closure" in text
    assert "sys.exit(1)" in text


def test_closure_gate_requires_three_consecutive_production_attempts():
    text = WORKFLOW.read_text(encoding="utf-8")
    marker = "if len(attempted) < 3:"
    start = text.index(marker)
    block = text[start:start + 400]
    assert "consecutive production attempts observed; 3 required" in block
    assert "sys.exit(1)" in block
    assert 'if run.get("conclusion") != "success" or not bot or bot.get("conclusion") != "success":' in text
    assert "Every non-state-only production invocation occupies a place in the" in text
    assert "is_persisted_state_skip(run, bot)" in text
    assert "and is_completed_production_attempt(r)" in text
    assert "is_completed_production_attempt," in text


def test_closure_gate_is_code_pinned_and_window_checks_are_per_run():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "def code_fingerprint(sha):" in text
    assert "dynamic_runtime_paths = {\"config/free_model_registry.yaml\"}" in text
    assert "non_runtime_paths = {" in text
    assert 'path.startswith("docs/")' in text
    assert 'path.startswith("digital_transformation_booklet/")' in text
    assert '"tests/test_production_closure_gate_integrity.py"' in text
    assert '"scripts/production_closure_contract.py"' in text
    assert '"tests/test_production_closure_contract.py"' in text
    assert "or is_non_runtime" in text
    assert "startsWith(" not in text
    assert "if len(distinct_fingerprints) != 1:" in text
    assert "def all_runs(pattern):" in text
    assert "return all(has(logs[r[\"run_number\"]], pattern) for r in window)" in text
    assert "if log_errors or len(logs) != 3:" in text


def test_closure_gate_uses_shared_strict_publication_evidence_contract():
    text = WORKFLOW.read_text(encoding="utf-8")
    helper = (WORKFLOW.parents[2] / "scripts" / "production_closure_contract.py").read_text(encoding="utf-8")
    assert "from scripts.production_closure_contract import (" in text
    assert "is_persisted_state_skip," in text
    assert "publish_evidence," in text
    assert "per_run_publish = {r[\"run_number\"]: publish_evidence(logs[r[\"run_number\"]]) for r in window}" in text
    assert "selected == 0" in helper
    assert "sent > 0" in helper
    assert r"\[Telegram Published\]" in helper
    assert "return zero_candidate_run" in helper
    assert "fail_closed_acceptance = has(text" not in text


def test_closure_gate_blocks_unresolved_evidence_with_failure_status():
    text = WORKFLOW.read_text(encoding="utf-8")
    marker = 'print("CLOSURE: BLOCKED — unresolved evidence:", ", ".join(blocked))'
    start = text.index(marker)
    assert "sys.exit(1)" in text[start:start + 400]


def test_closure_gate_has_no_push_trigger():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "\n  push:" not in text



def test_closure_gate_requires_people_bootstrap_and_fresh_llm_health():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert '"14_people_bootstrap_30_deliveries": people_bootstrap_complete' in text
    assert '"15_llm_health_fresh_for_latest_run": health_state_current' in text
    assert "people_bootstrap_state_complete" in text
    assert "health_snapshot_fresh" in text



def test_production_runs_are_serialized_without_canceling_active_attempts():
    run_workflow = WORKFLOW.parent / "run.yml"
    text = run_workflow.read_text(encoding="utf-8")
    assert "ai-future-radar-state-only" in text
    assert "ai-future-radar-production" in text
    assert "github.event_name == 'push'" in text
    assert "chore: persist production state [skip ci]" in text
    assert "cancel-in-progress: false" in text


def test_closure_gate_persists_final_status_only_after_strict_evidence_passes():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "contents: write" in text
    assert "def put_json(path, payload):" in text
    assert '"/contents/docs/PRODUCTION_CLOSURE_STATUS.md?ref=main"' in text
    assert '"/contents/docs/PRODUCTION_CLOSURE_STATUS.md"' in text
    assert "CLOSED / PRODUCTION BASELINE" in text
    assert "FINAL_STATUS_DOC:" in text
    assert "health_snapshot_fresh" in text
    assert "people_bootstrap_state_complete" in text
    assert '"14_people_bootstrap_30_deliveries": people_bootstrap_complete' in text
    assert '"15_llm_health_fresh_for_latest_run": health_state_current' in text
    blocked = text.index('print("CLOSURE: BLOCKED — unresolved evidence:"')
    close = text.index('closed_issue = patch_json("/issues/69"')
    persist = text.index('updated_status = put_json(')
    assert blocked < close < persist
    assert 'patch_json("/issues/69", {"state": "open", "state_reason": "reopened"})' in text


def test_production_source_checkout_is_pinned_and_mutable_state_is_refreshed_separately():
    run_workflow = (WORKFLOW.parent / "run.yml").read_text(encoding="utf-8")
    assert "ref: ${{ github.sha }}" in run_workflow
    assert "Refresh mutable production state from latest main" in run_workflow
    assert 'git show "origin/main:${path}" > "$path"' in run_workflow
    assert "[Production Source Revision] event_sha=${GITHUB_SHA} checkout_sha=${CHECKOUT_SHA}" in run_workflow
    assert 'if [[ "$CHECKOUT_SHA" != "$GITHUB_SHA" ]]' in run_workflow
    for path in (
        "data/seen.json",
        "data/telegram_feedback.json",
        "data/education_state.json",
        "data/publication_state.json",
        "data/llm_health.json",
        "config/free_model_registry.yaml",
    ):
        assert path in run_workflow


def test_closure_gate_requires_runtime_checkout_sha_to_match_event_sha():
    text = WORKFLOW.read_text(encoding="utf-8")
    helper = (WORKFLOW.parents[2] / "scripts" / "production_closure_contract.py").read_text(encoding="utf-8")
    assert "source_revision_matches_event," in text
    assert "def source_revision_matches_event(log_text: str, expected_sha: Any) -> bool:" in helper
    assert r"\[Production Source Revision\]" in helper
    assert '"16_runtime_source_revision_matches_event_sha": runtime_source_revision_pinned' in text
    assert "source_revision_matches_event(logs[run[\"run_number\"]], run.get(\"head_sha\"))" in text



def test_every_blocked_closure_path_reopens_the_definition_of_done_issue():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "def reopen_issue_on_block():" in text
    assert 'patch_json("/issues/69", {"state": "open", "state_reason": "reopened"})' in text
    assert text.count("reopen_issue_on_block()\n") >= text.count("sys.exit(1)")
