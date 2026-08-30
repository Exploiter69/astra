from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from .decisions import (
    ApplyResult,
    BlockReason,
    TurnDecision,
    TurnLifecycleState,
    TurnResult,
    TurnStatus,
)
from .recovery import (
    RollbackResult,
    build_recovery_prompt,
    capture_git_status,
    execute_checkpoint_rollback,
)
from .verification import execute_verification, select_project_verification


class AutonomousTurnEngine:
    """Run exactly one bounded detect/plan/apply/verify/recover turn."""

    def __init__(self, ctx: Any, memory_engine: Any = None):
        self.ctx = ctx
        self.memory_engine = memory_engine

    def get_verified_context(
        self,
        path_filter: Optional[str] = None,
        version: Optional[str] = None,
        tag: Optional[str] = None,
    ) -> Optional[str]:
        """Return authoritative memory context without granting execution authority."""
        if self.memory_engine is None:
            return None
        return self.memory_engine.export_context(
            path=path_filter,
            version=version,
            tag=tag,
        )

    def evaluate_preflight(
        self,
        raw_response: str,
        artifact: Any,
        plan: dict[str, Any],
        saved_fp: Optional[str],
        current_fp: str,
    ) -> TurnDecision:
        if not raw_response.strip() or getattr(artifact, "kind", None) == "empty":
            return TurnDecision(
                lifecycle_state=TurnLifecycleState.BLOCKED,
                can_proceed=False,
                reason="No model response found.",
                block_reason=BlockReason.EMPTY_RESPONSE,
                requires_confirmation=False,
            )

        if saved_fp and saved_fp != current_fp:
            return TurnDecision(
                lifecycle_state=TurnLifecycleState.BLOCKED,
                can_proceed=False,
                reason=(
                    "STALE RESPONSE — workspace changed since the recorded "
                    "outbound context. Apply blocked."
                ),
                block_reason=BlockReason.STALE_WORKSPACE,
            )

        git_env = getattr(getattr(self.ctx, "env", None), "git", None)
        if git_env is not None and git_env.is_repo() and bool(git_env.untracked_files()):
            return TurnDecision(
                lifecycle_state=TurnLifecycleState.BLOCKED,
                can_proceed=False,
                reason="Untracked files are present in the workspace. Autonomous mutation is blocked.",
                block_reason=BlockReason.UNTRACKED_FILES_PRESENT,
            )

        if getattr(artifact, "kind", None) == "unknown" or not getattr(artifact, "files", []):
            return TurnDecision(
                lifecycle_state=TurnLifecycleState.BLOCKED,
                can_proceed=False,
                reason="No actionable file changes detected.",
                block_reason=BlockReason.NO_ACTIONABLE_CHANGES,
                requires_confirmation=False,
            )

        if plan.get("risk") in {"high", "unknown"}:
            return TurnDecision(
                lifecycle_state=TurnLifecycleState.BLOCKED,
                can_proceed=False,
                reason="This response contains commands that are not eligible for unattended execution.",
                block_reason=BlockReason.HIGH_RISK_COMMANDS,
                risk_level="high",
            )

        verification_plan = select_project_verification(plan.get("project", {}))
        if not verification_plan.has_candidate:
            return TurnDecision(
                lifecycle_state=TurnLifecycleState.BLOCKED,
                can_proceed=False,
                reason="No approved verification candidate found for project profile. Turn requires review.",
                block_reason=BlockReason.NO_VERIFICATION_CANDIDATE,
                risk_level="review",
            )

        return TurnDecision(
            lifecycle_state=TurnLifecycleState.READY,
            can_proceed=True,
            reason="Low-risk actionable plan with ASTRA-approved verification is ready.",
            requires_confirmation=True,
            risk_level="low",
        )

    def execute_turn(
        self,
        raw_response: str,
        artifact: Any,
        plan: dict[str, Any],
        yes: bool = False,
        apply_fn: Optional[Callable[[Any, str, Any], ApplyResult]] = None,
        get_fingerprint_fn: Optional[Callable[[Any], str]] = None,
        confirm_fn: Optional[Callable[[str], str]] = None,
        record_fn: Optional[Callable[..., Any]] = None,
        rollback_fn: Optional[
            Callable[[Any, bool, bool, Optional[str]], RollbackResult]
        ] = None,
    ) -> TurnResult:
        current_fp = get_fingerprint_fn(self.ctx) if get_fingerprint_fn else ""
        state = self.ctx.storage.load_state() if hasattr(self.ctx, "storage") else {}
        saved_fp = state.get("workspace_fingerprint") if isinstance(state, dict) else None

        preflight = self.evaluate_preflight(
            raw_response=raw_response,
            artifact=artifact,
            plan=plan,
            saved_fp=saved_fp,
            current_fp=current_fp,
        )
        if not preflight.can_proceed:
            return TurnResult(
                status=TurnStatus.BLOCKED,
                lifecycle_state=TurnLifecycleState.BLOCKED,
                failure_reason=preflight.reason,
                workspace_fingerprint_before=current_fp,
                workspace_fingerprint_after=current_fp,
                metadata={"block_reason": preflight.block_reason},
            )

        if apply_fn is None:
            return TurnResult(
                status=TurnStatus.BLOCKED,
                lifecycle_state=TurnLifecycleState.BLOCKED,
                failure_reason="No apply function provided to autonomous turn engine.",
                workspace_fingerprint_before=current_fp,
                workspace_fingerprint_after=current_fp,
                metadata={"block_reason": BlockReason.APPLY_FAILED},
            )

        if not yes:
            if confirm_fn is None:
                return TurnResult(
                    status=TurnStatus.BLOCKED,
                    lifecycle_state=TurnLifecycleState.WAITING_CONFIRMATION,
                    failure_reason=(
                        "Confirmation is required before autonomous mutation, "
                        "but no confirmation function was provided."
                    ),
                    workspace_fingerprint_before=current_fp,
                    workspace_fingerprint_after=current_fp,
                    metadata={"block_reason": BlockReason.CONFIRMATION_REQUIRED},
                )

            answer = confirm_fn(
                "Apply this low-risk file plan? (y/n): "
            ).strip().lower()
            if answer != "y":
                return TurnResult(
                    status=TurnStatus.STOPPED_BY_USER,
                    lifecycle_state=TurnLifecycleState.BLOCKED,
                    failure_reason="Autopilot stopped before mutation.",
                    workspace_fingerprint_before=current_fp,
                    workspace_fingerprint_after=current_fp,
                    metadata={"block_reason": BlockReason.USER_ABORTED},
                )

        before_fp = get_fingerprint_fn(self.ctx) if get_fingerprint_fn else ""
        created_paths = tuple(
            str(file.path)
            for file in getattr(artifact, "files", [])
            if getattr(file, "operation", None) == "create"
            and not Path(file.path).exists()
        )
        apply_res = apply_fn(self.ctx, raw_response, artifact)
        after_fp = get_fingerprint_fn(self.ctx) if get_fingerprint_fn else ""
        rollback_executor = rollback_fn or execute_checkpoint_rollback

        if not apply_res.success and not apply_res.mutation_attempted:
            return TurnResult(
                status=TurnStatus.BLOCKED,
                lifecycle_state=TurnLifecycleState.BLOCKED,
                applied=False,
                mutation_attempted=False,
                checkpoint_created=apply_res.checkpoint_created,
                checkpoint_ref=apply_res.checkpoint_ref,
                failure_reason=apply_res.error or "Apply preflight failed before mutation.",
                workspace_fingerprint_before=before_fp,
                workspace_fingerprint_after=after_fp or before_fp,
                metadata={
                    "block_reason": apply_res.block_reason or BlockReason.APPLY_FAILED
                },
            )

        if not apply_res.success:
            rollback_outcome = rollback_executor(
                self.ctx,
                apply_res.mutation_attempted,
                apply_res.checkpoint_created,
                apply_res.checkpoint_ref,
            )
            new_fp = get_fingerprint_fn(self.ctx) if get_fingerprint_fn else after_fp
            return TurnResult(
                status=TurnStatus.RECOVERY_REQUIRED,
                lifecycle_state=TurnLifecycleState.RECOVERY_REQUIRED,
                mutation_attempted=True,
                checkpoint_created=apply_res.checkpoint_created,
                checkpoint_ref=apply_res.checkpoint_ref,
                rollback_attempted=rollback_outcome.attempted,
                rollback_succeeded=rollback_outcome.succeeded,
                rollback_message=rollback_outcome.message,
                failure_reason=apply_res.error or "Mutation failed during apply.",
                workspace_fingerprint_before=before_fp,
                workspace_fingerprint_after=new_fp,
                metadata={
                    "block_reason": apply_res.block_reason or BlockReason.APPLY_FAILED
                },
            )

        if before_fp and after_fp and before_fp == after_fp:
            rollback_outcome = rollback_executor(
                self.ctx,
                apply_res.mutation_attempted,
                apply_res.checkpoint_created,
                apply_res.checkpoint_ref,
            )
            return TurnResult(
                status=TurnStatus.NO_MUTATION,
                lifecycle_state=TurnLifecycleState.BLOCKED,
                applied=False,
                mutation_attempted=apply_res.mutation_attempted,
                checkpoint_created=apply_res.checkpoint_created,
                checkpoint_ref=apply_res.checkpoint_ref,
                rollback_attempted=rollback_outcome.attempted,
                rollback_succeeded=rollback_outcome.succeeded,
                rollback_message=rollback_outcome.message,
                failure_reason="No workspace change was observed after apply; stopping the turn.",
                workspace_fingerprint_before=before_fp,
                workspace_fingerprint_after=after_fp,
                metadata={"block_reason": BlockReason.NO_MUTATION_OBSERVED},
            )

        verification_plan = select_project_verification(plan.get("project", {}))
        verification = execute_verification(verification_plan, cwd=Path("."))
        if not verification.executed or not verification.passed:
            failure_text = (
                f"Command failed: {verification.command}\n\n{(verification.output or '').strip()}"
                if verification.command
                else (verification.reason or "Verification failed or was not executed.")
            )
            rollback_outcome = rollback_executor(
                self.ctx,
                apply_res.mutation_attempted,
                apply_res.checkpoint_created,
                apply_res.checkpoint_ref,
            )
            git_status = capture_git_status(self.ctx)
            new_fp = get_fingerprint_fn(self.ctx) if get_fingerprint_fn else ""
            if record_fn:
                record_fn(
                    self.ctx,
                    "autopilot-failed",
                    tests_passed=False,
                    workspace_fingerprint=new_fp,
                    last_result="failed",
                    failure=failure_text,
                    rollback_succeeded=rollback_outcome.succeeded,
                )
            recovery_prompt = build_recovery_prompt(failure_text, git_status)
            if hasattr(self.ctx, "copy_to_clipboard"):
                self.ctx.copy_to_clipboard(recovery_prompt, label="recovery")
            return TurnResult(
                status=TurnStatus.RECOVERY_REQUIRED,
                lifecycle_state=TurnLifecycleState.RECOVERY_REQUIRED,
                applied=True,
                mutation_attempted=apply_res.mutation_attempted,
                checkpoint_created=apply_res.checkpoint_created,
                checkpoint_ref=apply_res.checkpoint_ref,
                verification_passed=False,
                verification_executed=verification.executed,
                verification_command=verification.command,
                verification_output=verification.output,
                rollback_attempted=rollback_outcome.attempted,
                rollback_succeeded=rollback_outcome.succeeded,
                rollback_message=rollback_outcome.message,
                failure_reason=failure_text,
                recovery_prompt=recovery_prompt,
                workspace_fingerprint_before=before_fp,
                workspace_fingerprint_after=new_fp,
            )

        final_fp = get_fingerprint_fn(self.ctx) if get_fingerprint_fn else ""
        if record_fn:
            record_fn(
                self.ctx,
                "autopilot-success",
                tests_passed=True,
                workspace_fingerprint=final_fp,
                last_result="success",
            )
        return TurnResult(
            status=TurnStatus.SUCCEEDED,
            lifecycle_state=TurnLifecycleState.SUCCEEDED,
            applied=True,
            mutation_attempted=apply_res.mutation_attempted,
            checkpoint_created=apply_res.checkpoint_created,
            checkpoint_ref=apply_res.checkpoint_ref,
            verification_passed=True,
            verification_executed=True,
            verification_command=verification.command,
            verification_output=verification.output,
            workspace_fingerprint_before=before_fp,
            workspace_fingerprint_after=final_fp,
        )
