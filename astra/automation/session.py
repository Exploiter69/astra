
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from ..memory.manager import EngineeringMemoryEngine
from ..memory.models import MemoryCategory, MemoryFilter
from ..planning.models import TaskPlan
from .decisions import TurnStatus
from .decomposition import DEFAULT_MAX_STEPS
from .session_models import (
    SessionLifecycleState,
    SessionResult,
    SessionTerminalStatus,
    StepResult,
    TaskSession,
    TaskStep,
)
from .turn import AutonomousTurnEngine


class BoundedTaskSessionEngine:
    def __init__(self, ctx: Any, memory_engine: Optional[EngineeringMemoryEngine] = None, max_session_steps: int = DEFAULT_MAX_STEPS):
        if max_session_steps < 1:
            raise ValueError("max_session_steps must be >= 1")
        self.ctx = ctx
        self.memory_engine = memory_engine
        self.max_session_steps = max_session_steps

    def retrieve_verified_memory(
        self,
        path: Optional[str] = None,
        category: Optional[MemoryCategory] = None,
        version: Optional[str] = None,
        tag: Optional[str] = None,
    ) -> Optional[str]:
        if self.memory_engine is None:
            return None
        records = self.memory_engine.retrieve_records(
            MemoryFilter(category=category, path=path, version=version, tag=tag, verified_only=True)
        )
        if not records:
            return None
        lines = [
            "# ASTRA VERIFIED ENGINEERING MEMORY",
            "",
            "Only VERIFIED records are authoritative.",
            "Memory never grants execution authority.",
            "",
        ]
        for record in records:
            location = f" [{record.path}]" if record.path else ""
            lines.append(f"- [{record.category.value.upper()}]{location} {record.title}: {record.statement}")
            lines.append(f"  Evidence: {record.evidence}")
            lines.append(f"  Memory ID: {record.record_id}")
        return "\n".join(lines)

    @staticmethod
    def _norm(path: str) -> str:
        return Path(path).as_posix().lstrip("./")

    def _scope_check(self, step: TaskStep, artifact: Any) -> tuple[bool, Optional[str]]:
        if not step.declared_files:
            return True, None
        declared = {self._norm(x) for x in step.declared_files}
        for file_artifact in getattr(artifact, "files", []):
            actual = self._norm(str(file_artifact.path))
            if actual not in declared:
                return False, actual
        return True, None

    def _result(self, session: TaskSession, status: SessionTerminalStatus, lifecycle: SessionLifecycleState, results: list[StepResult], initial_fp: str, final_fp: str, memory: Optional[str], failed_step_index: Optional[int] = None, recovery_required: bool = False, reason: Optional[str] = None) -> SessionResult:
        return SessionResult(
            session_id=session.session_id,
            status=status,
            lifecycle_state=lifecycle,
            total_steps=len(session.steps),
            completed_steps=sum(1 for r in results if r.succeeded),
            failed_step_index=failed_step_index,
            recovery_required=recovery_required,
            step_results=tuple(results),
            memory_context_used=memory,
            initial_workspace_fingerprint=initial_fp,
            final_workspace_fingerprint=final_fp,
            reason=reason,
        )

    def run_plan(
        self,
        plan: TaskPlan,
        yes: bool = False,
        plan_summary_fn=None,
        apply_fn=None,
        get_fingerprint_fn=None,
        confirm_fn=None,
        record_fn=None,
        rollback_fn=None,
    ) -> SessionResult:
        """Execute only a fully executable TaskPlan through run_session()."""
        if plan.is_blocked:
            return SessionResult(
                session_id=plan.plan_id,
                status=SessionTerminalStatus.BLOCKED,
                lifecycle_state=SessionLifecycleState.BLOCKED,
                total_steps=len(plan.steps),
                completed_steps=0,
                memory_context_used=self.retrieve_verified_memory(),
                initial_workspace_fingerprint=plan.fingerprint_at_creation,
                final_workspace_fingerprint=plan.fingerprint_at_creation,
                reason=f"Task plan is blocked: {plan.metadata.get('block_reason', 'blocked')}",
            )

        if not plan.is_executable:
            return SessionResult(
                session_id=plan.plan_id,
                status=SessionTerminalStatus.BLOCKED,
                lifecycle_state=SessionLifecycleState.BLOCKED,
                total_steps=len(plan.steps),
                completed_steps=0,
                memory_context_used=self.retrieve_verified_memory(),
                initial_workspace_fingerprint=plan.fingerprint_at_creation,
                final_workspace_fingerprint=plan.fingerprint_at_creation,
                reason="Task plan is dry-run only; executable raw_response payloads are required.",
            )

        current_fp = (
            get_fingerprint_fn(self.ctx)
            if get_fingerprint_fn
            else plan.fingerprint_at_creation
        )
        if plan.fingerprint_at_creation and current_fp != plan.fingerprint_at_creation:
            return SessionResult(
                session_id=plan.plan_id,
                status=SessionTerminalStatus.BLOCKED,
                lifecycle_state=SessionLifecycleState.BLOCKED,
                total_steps=len(plan.steps),
                completed_steps=0,
                memory_context_used=self.retrieve_verified_memory(),
                initial_workspace_fingerprint=plan.fingerprint_at_creation,
                final_workspace_fingerprint=current_fp,
                reason="Workspace changed since plan creation; replan required.",
            )

        task_steps = tuple(
            TaskStep(
                step_id=step.step_id,
                step_index=step.order - 1,
                title=step.title,
                raw_response=step.raw_response,
                declared_files=step.expected_files,
                expected_verification=step.expected_verification,
                metadata={
                    "objective": step.objective,
                    "rationale": step.rationale,
                    "evidence_refs": step.evidence_refs,
                    "dependencies": step.dependencies,
                },
            )
            for step in plan.steps
        )

        session = TaskSession(
            session_id=plan.plan_id,
            task_description=plan.goal.goal_text,
            max_steps=plan.max_steps,
            steps=task_steps,
            created_at=plan.created_at or "v1.5.0-rc1",
            metadata={
                "plan_risk": plan.risk.value,
                "is_replanned": plan.is_replanned,
            },
        )

        return self.run_session(
            session=session,
            yes=yes,
            plan_summary_fn=plan_summary_fn,
            apply_fn=apply_fn,
            get_fingerprint_fn=get_fingerprint_fn,
            confirm_fn=confirm_fn,
            record_fn=record_fn,
            rollback_fn=rollback_fn,
        )

    def run_session(
        self,
        session: TaskSession,
        yes: bool = False,
        plan_summary_fn: Optional[Callable[[Any, str], tuple[Any, dict[str, Any]]]] = None,
        apply_fn: Optional[Callable[[Any, str, Any], Any]] = None,
        get_fingerprint_fn: Optional[Callable[[Any], str]] = None,
        confirm_fn: Optional[Callable[[str], str]] = None,
        record_fn: Optional[Callable[..., Any]] = None,
        rollback_fn: Optional[Callable[..., Any]] = None,
    ) -> SessionResult:
        initial_fp = get_fingerprint_fn(self.ctx) if get_fingerprint_fn else ""
        current_fp = initial_fp
        memory = self.retrieve_verified_memory()
        results: list[StepResult] = []

        if not session.steps:
            return self._result(session, SessionTerminalStatus.BLOCKED, SessionLifecycleState.BLOCKED, results, initial_fp, current_fp, memory, reason="Task session contains zero actionable steps.")

        if plan_summary_fn is None or apply_fn is None:
            return self._result(session, SessionTerminalStatus.BLOCKED, SessionLifecycleState.BLOCKED, results, initial_fp, current_fp, memory, reason="Session requires both plan_summary_fn and apply_fn.")

        limit = min(len(session.steps), session.max_steps, self.max_session_steps)
        turn_engine = AutonomousTurnEngine(self.ctx, memory_engine=self.memory_engine)

        for idx in range(limit):
            step = session.steps[idx]
            step_before = get_fingerprint_fn(self.ctx) if get_fingerprint_fn else current_fp
            if idx > 0 and step_before != current_fp:
                return self._result(session, SessionTerminalStatus.BLOCKED, SessionLifecycleState.BLOCKED, results, initial_fp, step_before, memory, failed_step_index=idx, reason=f"Workspace changed unexpectedly before step {idx + 1}; session halted.")

            artifact, plan = plan_summary_fn(self.ctx, step.raw_response)
            allowed, offending = self._scope_check(step, artifact)
            if not allowed:
                return self._result(session, SessionTerminalStatus.BLOCKED, SessionLifecycleState.BLOCKED, results, initial_fp, step_before, memory, failed_step_index=idx, reason=f"Step {idx + 1} attempted to modify undeclared file: {offending}")

            turn_result = turn_engine.execute_turn(
                raw_response=step.raw_response,
                artifact=artifact,
                plan=plan,
                yes=yes,
                apply_fn=apply_fn,
                get_fingerprint_fn=get_fingerprint_fn,
                confirm_fn=confirm_fn,
                record_fn=record_fn,
                rollback_fn=rollback_fn,
            )

            step_after = (
                turn_result.workspace_fingerprint_after
                or (
                    get_fingerprint_fn(self.ctx)
                    if get_fingerprint_fn
                    else step_before
                )
            )
            current_fp = step_after
            results.append(
                StepResult(
                    step_id=step.step_id,
                    step_index=step.step_index,
                    turn_result=turn_result,
                    workspace_fingerprint_before=step_before,
                    workspace_fingerprint_after=step_after,
                    error=turn_result.failure_reason,
                )
            )

            if turn_result.status is TurnStatus.SUCCEEDED:
                continue
            if turn_result.status is TurnStatus.RECOVERY_REQUIRED:
                return self._result(session, SessionTerminalStatus.RECOVERY_REQUIRED, SessionLifecycleState.RECOVERY_REQUIRED, results, initial_fp, current_fp, memory, failed_step_index=idx, recovery_required=True, reason=f"Step {idx + 1} requires recovery.")
            if turn_result.status is TurnStatus.STOPPED_BY_USER:
                return self._result(session, SessionTerminalStatus.STOPPED_BY_USER, SessionLifecycleState.WAITING_CONFIRMATION, results, initial_fp, current_fp, memory, failed_step_index=idx, reason="User declined confirmation.")
            return self._result(
                session,
                SessionTerminalStatus.BLOCKED if turn_result.status is TurnStatus.BLOCKED else SessionTerminalStatus.FAILED,
                SessionLifecycleState.STEP_FAILED,
                results,
                initial_fp,
                current_fp,
                memory,
                failed_step_index=idx,
                reason=f"Step {idx + 1} did not complete: {turn_result.failure_reason or turn_result.status.value}",
            )

        if len(session.steps) > limit:
            return self._result(session, SessionTerminalStatus.MAX_STEPS_EXCEEDED, SessionLifecycleState.BLOCKED, results, initial_fp, current_fp, memory, failed_step_index=limit, reason=f"Bounded execution limit reached ({limit}).")

        return self._result(session, SessionTerminalStatus.COMPLETED, SessionLifecycleState.COMPLETED, results, initial_fp, current_fp, memory, reason="All session steps completed through the v1.2 turn engine.")
