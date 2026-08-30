from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from astra.automation.decisions import (
    ApplyResult,
    BlockReason,
    TurnLifecycleState,
    TurnStatus,
)
from astra.automation.recovery import execute_checkpoint_rollback
from astra.automation.turn import AutonomousTurnEngine
from astra.automation.verification import (
    VerificationPlan,
    execute_verification,
    select_project_verification,
)
from astra.models.artifacts import DetectedArtifact, FileArtifact


@pytest.fixture
def mock_ctx():
    ctx = MagicMock()
    ctx.storage.load_state.return_value = {"workspace_fingerprint": "fp_base"}
    ctx.read_clipboard.return_value = ""
    ctx.env.git.is_repo.return_value = True
    ctx.env.git.has_uncommitted_changes.return_value = False
    ctx.env.git.untracked_files.return_value = []
    ctx.env.git.status_porcelain.return_value = " M astra/core.py"
    ctx.env.git.reset_hard_head.return_value = MagicMock(returncode=0, stderr="")
    ctx.env.git.stash_pop.return_value = MagicMock(returncode=0, stderr="")
    ctx.env.git.apply_check.return_value = MagicMock(returncode=0, stderr="")
    ctx.env.git.apply.return_value = MagicMock(returncode=0, stderr="")
    return ctx


def artifact(kind="unified_diff", operation="modify"):
    return DetectedArtifact(
        kind=kind,
        confidence=1.0,
        files=[FileArtifact("a.py", "content", operation)],
    )


def test_lifecycle_states_are_explicit_and_complete():
    assert {state.name for state in TurnLifecycleState} == {
        "READY",
        "BLOCKED",
        "WAITING_CONFIRMATION",
        "APPLYING",
        "VERIFYING",
        "SUCCEEDED",
        "FAILED",
        "RECOVERY_REQUIRED",
    }


def test_select_project_verification_is_astRA_owned_and_first_safe_wins():
    plan = select_project_verification(
        {"test_candidates": ["rm -rf /", "python -m pytest", "pytest"]}
    )
    assert plan.selected_command == "python -m pytest"
    assert plan.has_candidate is True


def test_select_project_verification_has_no_candidate_for_unsafe_profile():
    plan = select_project_verification(
        {"test_candidates": ["bash evil.sh", "rm -rf /"]}
    )
    assert plan.has_candidate is False
    assert plan.selected_command is None


def test_execute_verification_success_uses_safe_runner():
    runner = MagicMock(return_value=(True, "69 passed"))
    result = execute_verification(
        VerificationPlan(selected_command="pytest", has_candidate=True),
        runner=runner,
    )
    assert result.executed is True
    assert result.passed is True
    assert result.command == "pytest"
    runner.assert_called_once_with("pytest", Path("."))


def test_execute_verification_failure_captures_output():
    runner = MagicMock(return_value=(False, "FAILED tests/test_turn.py"))
    result = execute_verification(
        VerificationPlan(selected_command="pytest", has_candidate=True),
        runner=runner,
    )
    assert result.executed is True
    assert result.passed is False
    assert "FAILED tests/test_turn.py" in (result.output or "")


def test_execute_verification_rejects_policy_violation_even_if_plan_claims_safe():
    runner = MagicMock(return_value=(True, "should not run"))
    result = execute_verification(
        VerificationPlan(selected_command="rm -rf /", has_candidate=True),
        runner=runner,
    )
    assert result.executed is False
    assert result.passed is False
    runner.assert_not_called()


def test_rollback_does_nothing_when_no_mutation_was_attempted(mock_ctx):
    result = execute_checkpoint_rollback(
        mock_ctx,
        mutation_attempted=False,
        checkpoint_created=False,
        checkpoint_ref=None,
    )
    assert result.attempted is False
    assert result.succeeded is True
    mock_ctx.env.git.reset_hard_head.assert_not_called()
    mock_ctx.env.git.stash_pop.assert_not_called()


def test_rollback_missing_exact_checkpoint_ref_refuses_reset(mock_ctx):
    result = execute_checkpoint_rollback(
        mock_ctx,
        mutation_attempted=True,
        checkpoint_created=True,
        checkpoint_ref=None,
    )
    assert result.attempted is True
    assert result.succeeded is False
    assert "refusing reset" in result.message
    mock_ctx.env.git.reset_hard_head.assert_not_called()
    mock_ctx.env.git.stash_pop.assert_not_called()


def test_rollback_clean_workspace_resets_without_stash_pop(mock_ctx):
    result = execute_checkpoint_rollback(
        mock_ctx,
        mutation_attempted=True,
        checkpoint_created=False,
        checkpoint_ref=None,
    )
    assert result.succeeded is True
    mock_ctx.env.git.reset_hard_head.assert_called_once()
    mock_ctx.env.git.stash_pop.assert_not_called()


def test_rollback_dirty_workspace_uses_exact_checkpoint_ref(mock_ctx):
    result = execute_checkpoint_rollback(
        mock_ctx,
        mutation_attempted=True,
        checkpoint_created=True,
        checkpoint_ref="stash@{2}",
    )
    assert result.succeeded is True
    mock_ctx.env.git.reset_hard_head.assert_called_once()
    mock_ctx.env.git.stash_pop.assert_called_once_with("stash@{2}")


def test_rollback_reset_failure_is_visible(mock_ctx):
    mock_ctx.env.git.reset_hard_head.return_value = MagicMock(
        returncode=1, stderr="index locked"
    )
    result = execute_checkpoint_rollback(
        mock_ctx,
        mutation_attempted=True,
        checkpoint_created=True,
        checkpoint_ref="stash@{0}",
    )
    assert result.succeeded is False
    assert "index locked" in result.message
    mock_ctx.env.git.stash_pop.assert_not_called()


def test_rollback_stash_pop_failure_is_visible(mock_ctx):
    mock_ctx.env.git.stash_pop.return_value = MagicMock(
        returncode=1, stderr="conflict"
    )
    result = execute_checkpoint_rollback(
        mock_ctx,
        mutation_attempted=True,
        checkpoint_created=True,
        checkpoint_ref="stash@{0}",
    )
    assert result.succeeded is False
    assert "conflict" in result.message


def test_preflight_blocks_empty_response(mock_ctx):
    engine = AutonomousTurnEngine(mock_ctx)
    result = engine.evaluate_preflight(
        "", DetectedArtifact(kind="empty", confidence=1.0), {}, "fp_base", "fp_base"
    )
    assert result.can_proceed is False
    assert result.block_reason == BlockReason.EMPTY_RESPONSE


def test_preflight_blocks_stale_workspace(mock_ctx):
    engine = AutonomousTurnEngine(mock_ctx)
    result = engine.evaluate_preflight(
        "diff",
        artifact(),
        {"risk": "low", "project": {"test_candidates": ["pytest"]}},
        "fp_saved",
        "fp_different",
    )
    assert result.can_proceed is False
    assert result.block_reason == BlockReason.STALE_WORKSPACE


def test_preflight_blocks_untracked_files(mock_ctx):
    mock_ctx.env.git.untracked_files.return_value = [Path("scratch.txt")]
    engine = AutonomousTurnEngine(mock_ctx)
    result = engine.evaluate_preflight(
        "diff",
        artifact(),
        {"risk": "low", "project": {"test_candidates": ["pytest"]}},
        "fp_base",
        "fp_base",
    )
    assert result.can_proceed is False
    assert result.block_reason == BlockReason.UNTRACKED_FILES_PRESENT


def test_preflight_blocks_high_risk_commands(mock_ctx):
    engine = AutonomousTurnEngine(mock_ctx)
    result = engine.evaluate_preflight(
        "diff",
        artifact(),
        {"risk": "high", "project": {"test_candidates": ["pytest"]}},
        "fp_base",
        "fp_base",
    )
    assert result.can_proceed is False
    assert result.block_reason == BlockReason.HIGH_RISK_COMMANDS


def test_preflight_blocks_without_verification_candidate(mock_ctx):
    engine = AutonomousTurnEngine(mock_ctx)
    result = engine.evaluate_preflight(
        "diff",
        artifact(),
        {"risk": "low", "project": {"test_candidates": []}},
        "fp_base",
        "fp_base",
    )
    assert result.can_proceed is False
    assert result.block_reason == BlockReason.NO_VERIFICATION_CANDIDATE


def test_apply_fn_missing_is_fail_closed(mock_ctx):
    engine = AutonomousTurnEngine(mock_ctx)
    result = engine.execute_turn(
        raw_response="diff",
        artifact=artifact(),
        plan={"risk": "low", "project": {"test_candidates": ["pytest"]}},
        yes=True,
        get_fingerprint_fn=lambda _: "fp_base",
    )
    assert result.status == TurnStatus.BLOCKED
    assert result.applied is False
    assert result.metadata["block_reason"] == BlockReason.APPLY_FAILED


def test_user_decline_stops_before_mutation(mock_ctx):
    engine = AutonomousTurnEngine(mock_ctx)
    apply_mock = MagicMock()
    result = engine.execute_turn(
        raw_response="diff",
        artifact=artifact(),
        plan={"risk": "low", "project": {"test_candidates": ["pytest"]}},
        yes=False,
        apply_fn=apply_mock,
        get_fingerprint_fn=lambda _: "fp_base",
        confirm_fn=lambda _prompt: "n",
    )
    assert result.status == TurnStatus.STOPPED_BY_USER
    apply_mock.assert_not_called()


def test_exact_raw_response_and_artifact_reach_apply(mock_ctx):
    engine = AutonomousTurnEngine(mock_ctx)
    input_artifact = artifact()
    raw = "diff --git a/a.py b/a.py\n@@ -1 +1 @@\n-old\n+new\n"
    fingerprints = iter(["fp_base", "fp_base", "fp_after", "fp_after"])
    apply_mock = MagicMock(
        return_value=ApplyResult(success=True, mutation_attempted=True)
    )
    with patch("astra.automation.turn.execute_verification") as verify:
        verify.return_value = MagicMock(
            executed=True, passed=True, command="pytest", output="69 passed"
        )
        result = engine.execute_turn(
            raw_response=raw,
            artifact=input_artifact,
            plan={"risk": "low", "project": {"test_candidates": ["pytest"]}},
            yes=True,
            apply_fn=apply_mock,
            get_fingerprint_fn=lambda _: next(fingerprints),
        )
    assert result.status == TurnStatus.SUCCEEDED
    apply_mock.assert_called_once_with(mock_ctx, raw, input_artifact)
    verify.assert_called_once()


def test_apply_check_failure_aborts_before_checkpoint(mock_ctx):
    from astra.core.legacy import _apply_artifact_non_interactive

    mock_ctx.env.git.apply_check.return_value = MagicMock(
        returncode=1, stderr="patch does not apply"
    )
    with patch("astra.core.legacy.create_checkpoint") as checkpoint:
        result = _apply_artifact_non_interactive(
            mock_ctx,
            "diff --git a/a.py b/a.py\n@@ -0,0 +1 @@\n+1\n",
            artifact(),
        )
    assert result.success is False
    assert result.mutation_attempted is False
    assert result.block_reason == BlockReason.APPLY_CHECK_FAILED
    checkpoint.assert_not_called()
    mock_ctx.env.git.apply.assert_not_called()


def test_untracked_files_abort_before_checkpoint(mock_ctx):
    from astra.core.legacy import _apply_artifact_non_interactive

    mock_ctx.env.git.untracked_files.return_value = [Path("new.txt")]
    with patch("astra.core.legacy.create_checkpoint") as checkpoint:
        result = _apply_artifact_non_interactive(
            mock_ctx,
            "diff --git a/a.py b/a.py\n@@ -0,0 +1 @@\n+1\n",
            artifact(),
        )
    assert result.success is False
    assert result.mutation_attempted is False
    assert result.block_reason == BlockReason.UNTRACKED_FILES_PRESENT
    checkpoint.assert_not_called()
    mock_ctx.env.git.apply.assert_not_called()


def test_dirty_workspace_checkpoint_failure_aborts_before_mutation(mock_ctx):
    from astra.core.legacy import _apply_artifact_non_interactive

    mock_ctx.env.git.has_uncommitted_changes.return_value = True
    with patch("astra.core.legacy.create_checkpoint", return_value=False) as checkpoint:
        result = _apply_artifact_non_interactive(
            mock_ctx,
            "diff --git a/a.py b/a.py\n@@ -0,0 +1 @@\n+1\n",
            artifact(),
        )
    assert result.success is False
    assert result.mutation_attempted is False
    assert result.block_reason == BlockReason.CHECKPOINT_FAILED
    checkpoint.assert_called_once_with(mock_ctx)
    mock_ctx.env.git.apply.assert_not_called()


def test_dirty_workspace_missing_ref_aborts_before_mutation(mock_ctx):
    from astra.core.legacy import _apply_artifact_non_interactive

    mock_ctx.env.git.has_uncommitted_changes.return_value = True
    with patch("astra.core.legacy.create_checkpoint", return_value=True):
        with patch("astra.core.legacy.find_checkpoint_ref", return_value=None):
            result = _apply_artifact_non_interactive(
                mock_ctx,
                "diff --git a/a.py b/a.py\n@@ -0,0 +1 @@\n+1\n",
                artifact(),
            )
    assert result.success is False
    assert result.mutation_attempted is False
    assert result.block_reason == BlockReason.CHECKPOINT_REF_MISSING
    mock_ctx.env.git.reset_hard_head.assert_not_called()
    mock_ctx.env.git.stash_pop.assert_not_called()
    mock_ctx.env.git.apply.assert_not_called()


def test_dirty_workspace_rechecks_after_checkpoint_and_applies(mock_ctx):
    from astra.core.legacy import _apply_artifact_non_interactive

    mock_ctx.env.git.has_uncommitted_changes.return_value = True
    events = []

    def apply_check(_path):
        events.append("apply_check")
        return MagicMock(returncode=0, stderr="")

    def create_checkpoint(ctx):
        assert ctx is mock_ctx
        events.append("checkpoint")
        return True

    def apply(_path):
        events.append("apply")
        return MagicMock(returncode=0, stderr="")

    mock_ctx.env.git.apply_check.side_effect = apply_check
    mock_ctx.env.git.apply.side_effect = apply

    with patch("astra.core.legacy.create_checkpoint", side_effect=create_checkpoint):
        with patch("astra.core.legacy.find_checkpoint_ref", return_value="stash@{0}"):
            with patch("astra.core.legacy.run_syntax_preflight", return_value=True):
                result = _apply_artifact_non_interactive(
                    mock_ctx,
                    "diff --git a/a.py b/a.py\n@@ -0,0 +1 @@\n+1\n",
                    artifact(),
                )

    assert result.success is True
    assert result.mutation_attempted is True
    assert result.checkpoint_created is True
    assert result.checkpoint_ref == "stash@{0}"
    assert events == ["apply_check", "checkpoint", "apply_check", "apply"]


def test_dirty_workspace_second_apply_check_failure_restores_exact_checkpoint(mock_ctx):
    from astra.core.legacy import _apply_artifact_non_interactive

    mock_ctx.env.git.has_uncommitted_changes.return_value = True
    mock_ctx.env.git.apply_check.side_effect = [
        MagicMock(returncode=0, stderr=""),
        MagicMock(returncode=1, stderr="conflict after checkpoint"),
    ]
    with patch("astra.core.legacy.create_checkpoint", return_value=True):
        with patch("astra.core.legacy.find_checkpoint_ref", return_value="stash@{3}"):
            result = _apply_artifact_non_interactive(
                mock_ctx,
                "diff --git a/a.py b/a.py\n@@ -0,0 +1 @@\n+1\n",
                artifact(),
            )
    assert result.success is False
    assert result.mutation_attempted is False
    assert result.block_reason == BlockReason.APPLY_CHECK_FAILED
    mock_ctx.env.git.stash_pop.assert_called_once_with("stash@{3}")
    mock_ctx.env.git.apply.assert_not_called()


def test_apply_failure_marks_mutation_attempted(mock_ctx):
    from astra.core.legacy import _apply_artifact_non_interactive

    mock_ctx.env.git.apply.return_value = MagicMock(
        returncode=1, stderr="real apply failure"
    )
    result = _apply_artifact_non_interactive(
        mock_ctx,
        "diff --git a/a.py b/a.py\n@@ -0,0 +1 @@\n+1\n",
        artifact(),
    )
    assert result.success is False
    assert result.mutation_attempted is True
    assert result.block_reason == BlockReason.APPLY_FAILED


def test_json_manifest_uses_actual_patch_helper_signature(mock_ctx):
    from astra.core.legacy import _apply_artifact_non_interactive

    file_artifact = FileArtifact("new_mod.py", "x = 1\n", "create")
    detected = DetectedArtifact(kind="json", confidence=1.0, files=[file_artifact])
    with patch(
        "astra.core.legacy._make_unified_patch",
        return_value=(
            "diff --git a/new_mod.py b/new_mod.py\n"
            "new file mode 100644\n"
            "--- /dev/null\n+++ b/new_mod.py\n"
            "@@ -0,0 +1 @@\n+x = 1\n",
            [],
        ),
    ) as make_patch:
        with patch("astra.core.legacy.run_syntax_preflight", return_value=True):
            result = _apply_artifact_non_interactive(
                mock_ctx,
                '{"files": [{"path": "new_mod.py"}]}',
                detected,
            )
    assert result.success is True
    make_patch.assert_called_once_with([file_artifact])
    mock_ctx.env.git.apply_check.assert_called_once()
    mock_ctx.env.git.apply.assert_called_once()


def test_turn_engine_success_requires_real_verification(mock_ctx):
    engine = AutonomousTurnEngine(mock_ctx)
    fingerprints = iter(["fp_base", "fp_base", "fp_after", "fp_after"])
    apply_mock = MagicMock(
        return_value=ApplyResult(success=True, mutation_attempted=True)
    )
    with patch("astra.automation.turn.execute_verification") as verify:
        verify.return_value = MagicMock(
            executed=True, passed=True, command="pytest", output="69 passed"
        )
        result = engine.execute_turn(
            raw_response="diff",
            artifact=artifact(),
            plan={"risk": "low", "project": {"test_candidates": ["pytest"]}},
            yes=True,
            apply_fn=apply_mock,
            get_fingerprint_fn=lambda _: next(fingerprints),
        )
    assert result.status == TurnStatus.SUCCEEDED
    assert result.verification_executed is True
    assert result.verification_passed is True
    verify.assert_called_once()


def test_turn_engine_verification_failure_triggers_rollback_and_recovery(mock_ctx):
    engine = AutonomousTurnEngine(mock_ctx)
    fingerprints = iter(["fp_base", "fp_base", "fp_after", "fp_after"])
    apply_mock = MagicMock(
        return_value=ApplyResult(
            success=True,
            mutation_attempted=True,
            checkpoint_created=True,
            checkpoint_ref="stash@{0}",
        )
    )
    with patch("astra.automation.turn.execute_verification") as verify:
        verify.return_value = MagicMock(
            executed=True,
            passed=False,
            command="pytest",
            output="FAILED tests/test_core.py",
        )
        result = engine.execute_turn(
            raw_response="diff",
            artifact=artifact(),
            plan={"risk": "low", "project": {"test_candidates": ["pytest"]}},
            yes=True,
            apply_fn=apply_mock,
            get_fingerprint_fn=lambda _: next(fingerprints),
        )
    assert result.status == TurnStatus.RECOVERY_REQUIRED
    assert result.lifecycle_state == TurnLifecycleState.RECOVERY_REQUIRED
    assert result.verification_executed is True
    assert result.verification_passed is False
    assert result.rollback_succeeded is True
    mock_ctx.env.git.reset_hard_head.assert_called_once()
    mock_ctx.env.git.stash_pop.assert_called_once_with("stash@{0}")
    mock_ctx.copy_to_clipboard.assert_called_once()


def test_turn_engine_apply_failure_after_mutation_triggers_rollback(mock_ctx):
    engine = AutonomousTurnEngine(mock_ctx)
    apply_mock = MagicMock(
        return_value=ApplyResult(
            success=False,
            mutation_attempted=True,
            checkpoint_created=True,
            checkpoint_ref="stash@{1}",
            error="git.apply failed",
            block_reason=BlockReason.APPLY_FAILED,
        )
    )
    fps = ["fp_base", "fp_base", "fp_after"]
    result = engine.execute_turn(
        raw_response="diff",
        artifact=artifact(),
        plan={"risk": "low", "project": {"test_candidates": ["pytest"]}},
        yes=True,
        apply_fn=apply_mock,
        get_fingerprint_fn=lambda _: fps.pop(0) if fps else "fp_after",
    )
    assert result.status == TurnStatus.RECOVERY_REQUIRED
    assert result.rollback_succeeded is True
    mock_ctx.env.git.reset_hard_head.assert_called_once()
    mock_ctx.env.git.stash_pop.assert_called_once_with("stash@{1}")


def test_turn_engine_no_mutation_is_not_success(mock_ctx):
    engine = AutonomousTurnEngine(mock_ctx)
    apply_mock = MagicMock(
        return_value=ApplyResult(success=True, mutation_attempted=True)
    )
    fingerprints = iter(["fp_base", "fp_base", "fp_base", "fp_base"])
    result = engine.execute_turn(
        raw_response="diff",
        artifact=artifact(),
        plan={"risk": "low", "project": {"test_candidates": ["pytest"]}},
        yes=True,
        apply_fn=apply_mock,
        get_fingerprint_fn=lambda _: next(fingerprints),
    )
    assert result.status == TurnStatus.NO_MUTATION
    assert result.applied is False


def test_turn_engine_bounded_single_turn(mock_ctx):
    engine = AutonomousTurnEngine(mock_ctx)
    apply_mock = MagicMock(
        return_value=ApplyResult(success=True, mutation_attempted=True)
    )
    fingerprints = iter(["fp_base", "fp_base", "fp_after", "fp_after"])
    with patch("astra.automation.turn.execute_verification") as verify:
        verify.return_value = MagicMock(
            executed=True, passed=True, command="pytest", output="ok"
        )
        result = engine.execute_turn(
            raw_response="diff",
            artifact=artifact(),
            plan={"risk": "low", "project": {"test_candidates": ["pytest"]}},
            yes=True,
            apply_fn=apply_mock,
            get_fingerprint_fn=lambda _: next(fingerprints),
        )
    assert result.status == TurnStatus.SUCCEEDED
    assert apply_mock.call_count == 1
    assert verify.call_count == 1


def test_cmd_autopilot_file_input_reaches_engine_with_exact_raw(tmp_path):
    raw = "diff --git a/a.py b/a.py\n@@ -1 +1 @@\n-old\n+new\n"
    response_file = tmp_path / "response.diff"
    response_file.write_text(raw, encoding="utf-8")

    from astra.core.legacy import cmd_autopilot_35

    ctx = MagicMock()
    artifact_obj = artifact()
    with patch("astra.core.legacy._plan_summary_35_final", return_value=(artifact_obj, {"risk": "low", "project": {"test_candidates": ["pytest"]}, "commands": []})), \
         patch("astra.core.legacy.print_artifact_report"), \
         patch("astra.core.legacy._print_plan_35"), \
         patch("astra.automation.turn.AutonomousTurnEngine") as engine_cls:
        engine_cls.return_value.execute_turn.return_value = MagicMock(status=TurnStatus.SUCCEEDED)
        with patch("astra.core.legacy.UI.success"):
            cmd_autopilot_35(ctx, ["--yes", str(response_file)])

    kwargs = engine_cls.return_value.execute_turn.call_args.kwargs
    assert kwargs["raw_response"] == raw
