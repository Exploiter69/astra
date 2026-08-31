"""v1.7 bounded autonomous controller with explicit safe resume support."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from ..memory.manager import EngineeringMemoryEngine
from ..planning.autonomous import EvidenceGroundedPlanner
from ..planning.models import (
    PlannerDecisionState,
    TaskPlan,
)
from ..planning.observation import observe_repository
from .decomposition import DEFAULT_MAX_STEPS
from .decisions import TurnLifecycleState, TurnResult, TurnStatus
from .resume_state import AutonomousRunState
from .session import BoundedTaskSessionEngine
from .session_models import (
    SessionResult,
    SessionTerminalStatus,
    StepResult,
    TaskSession,
    TaskStep,
)


@dataclass(frozen=True)
class AutonomousControllerResult:
    plan_id: str
    status: SessionTerminalStatus
    completed_steps: int
    total_steps: int
    selected_steps: tuple[str, ...] = ()
    session_results: tuple[SessionResult, ...] = ()
    reason: str = ""
    state_recorded: bool = False

    @property
    def succeeded(self) -> bool:
        return self.status is SessionTerminalStatus.COMPLETED


class BoundedAutonomousController:
    """Selects exactly one safe planner step at a time."""

    _RESUME_BLOCKED = frozenset({
        "completed",
        "failed",
        "recovery_required",
        "blocked",
        "stopped_by_user",
        "max_steps_exceeded",
    })

    def __init__(
        self,
        ctx: Any,
        memory_engine: Optional[EngineeringMemoryEngine] = None,
        planner: Optional[EvidenceGroundedPlanner] = None,
        max_steps: int = DEFAULT_MAX_STEPS,
    ):
        if max_steps < 1:
            raise ValueError("max_steps must be >= 1")

        self.ctx = ctx
        self.memory_engine = memory_engine
        self.planner = planner or EvidenceGroundedPlanner(max_steps=max_steps)
        self.max_steps = min(max_steps, self.planner.max_steps)

    def _now(self) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def _load_state(self) -> Optional[AutonomousRunState]:
        storage = getattr(self.ctx, "storage", None)
        load_state = getattr(storage, "load_state", None)
        if not callable(load_state):
            return None

        try:
            raw = load_state()
            payload = raw.get("autonomous_run") if isinstance(raw, dict) else None
            if not isinstance(payload, dict):
                return None
            return AutonomousRunState.from_dict(payload)
        except (TypeError, ValueError, KeyError):
            return None

    def _save_state(
        self,
        plan: TaskPlan,
        *,
        next_step_index: int,
        completed_step_ids: list[str],
        selected_steps: list[str],
        workspace_fingerprint: str,
        status: str,
        recovery_required: bool = False,
        reason: str = "",
    ) -> bool:
        storage = getattr(self.ctx, "storage", None)
        save_state = getattr(storage, "save_state", None)
        if not callable(save_state):
            return False

        state = AutonomousRunState(
            plan_id=plan.plan_id,
            next_step_index=next_step_index,
            completed_step_ids=tuple(completed_step_ids),
            selected_steps=tuple(selected_steps),
            workspace_fingerprint=workspace_fingerprint,
            plan_fingerprint=plan.fingerprint_at_creation,
            status=status,
            recovery_required=recovery_required,
            reason=reason,
            updated_at=self._now(),
        )

        try:
            save_state(
                "autonomous-run",
                status == "completed",
                autonomous_run=state.to_dict(),
            )
            return True
        except Exception:
            return False

    def _finish(
        self,
        plan: TaskPlan,
        result: AutonomousControllerResult,
    ) -> AutonomousControllerResult:
        recorded = self._save_state(
            plan,
            next_step_index=result.completed_steps,
            completed_step_ids=list(result.selected_steps[:result.completed_steps]),
            selected_steps=list(result.selected_steps),
            workspace_fingerprint="",
            status=result.status.value,
            recovery_required=result.status
            is SessionTerminalStatus.RECOVERY_REQUIRED,
            reason=result.reason,
        )
        return AutonomousControllerResult(
            plan_id=result.plan_id,
            status=result.status,
            completed_steps=result.completed_steps,
            total_steps=result.total_steps,
            selected_steps=result.selected_steps,
            session_results=result.session_results,
            reason=result.reason,
            state_recorded=recorded,
        )

    @staticmethod
    def _synthetic_success(
        step: TaskStep,
        index: int,
    ) -> StepResult:
        turn = TurnResult(
            status=TurnStatus.SUCCEEDED,
            lifecycle_state=TurnLifecycleState.SUCCEEDED,
            applied=True,
            mutation_attempted=True,
        )
        return StepResult(
            step_id=step.step_id,
            step_index=index,
            turn_result=turn,
        )

    def _resume_start(
        self,
        plan: TaskPlan,
        resume: bool,
    ) -> tuple[Optional[AutonomousRunState], Optional[str]]:
        if not resume:
            return None, None

        state = self._load_state()
        if state is None:
            return None, "No valid persisted autonomous run state is available."

        if state.status in self._RESUME_BLOCKED:
            return None, (
                f"Persisted autonomous run is terminal ({state.status}) "
                "and cannot be resumed."
            )

        if state.plan_id != plan.plan_id:
            return None, "Persisted run belongs to a different plan."

        if state.plan_fingerprint != plan.fingerprint_at_creation:
            return None, "Plan fingerprint differs from persisted autonomous state."

        if state.next_step_index > len(plan.steps):
            return None, "Persisted next_step_index exceeds the current plan."

        expected_ids = tuple(
            step.step_id
            for step in plan.steps[:state.next_step_index]
        )
        if tuple(state.completed_step_ids) != expected_ids:
            return None, "Persisted completed-step sequence does not match the plan."

        observation = observe_repository(self.ctx)

        if observation.untracked_files:
            return None, "Untracked files are present; resume is blocked."

        if not state.workspace_fingerprint:
            return None, (
                "Persisted autonomous state has no workspace fingerprint; "
                "refusing to resume without verifiable workspace evidence."
            )

        if observation.workspace_fingerprint != state.workspace_fingerprint:
            return None, "Workspace changed since the persisted autonomous checkpoint."

        return state, None

    def run(
        self,
        plan: TaskPlan,
        yes: bool = False,
        resume: bool = False,
        plan_summary_fn: Optional[
            Callable[[Any, str], tuple[Any, dict[str, Any]]]
        ] = None,
        apply_fn: Optional[Callable[[Any, str, Any], Any]] = None,
        get_fingerprint_fn: Optional[Callable[[Any], str]] = None,
        confirm_fn: Optional[Callable[[str], str]] = None,
        record_fn: Optional[Callable[..., Any]] = None,
        rollback_fn: Optional[Callable[..., Any]] = None,
    ) -> AutonomousControllerResult:
        total = len(plan.steps)

        if plan.is_blocked:
            return self._finish(
                plan,
                AutonomousControllerResult(
                    plan_id=plan.plan_id,
                    status=SessionTerminalStatus.BLOCKED,
                    completed_steps=0,
                    total_steps=total,
                    reason=f"Task plan is blocked: {plan.metadata.get('block_reason', 'blocked')}",
                ),
            )

        if not plan.is_executable:
            return self._finish(
                plan,
                AutonomousControllerResult(
                    plan_id=plan.plan_id,
                    status=SessionTerminalStatus.BLOCKED,
                    completed_steps=0,
                    total_steps=total,
                    reason="Task plan contains non-executable dry-run steps.",
                ),
            )

        persisted, resume_error = self._resume_start(plan, resume)
        if resume and resume_error:
            return self._finish(
                plan,
                AutonomousControllerResult(
                    plan_id=plan.plan_id,
                    status=SessionTerminalStatus.BLOCKED,
                    completed_steps=0,
                    total_steps=total,
                    reason=resume_error,
                ),
            )

        observation = observe_repository(self.ctx)
        if not resume and (
            plan.fingerprint_at_creation
            and observation.workspace_fingerprint
            != plan.fingerprint_at_creation
        ):
            return self._finish(
                plan,
                AutonomousControllerResult(
                    plan_id=plan.plan_id,
                    status=SessionTerminalStatus.BLOCKED,
                    completed_steps=0,
                    total_steps=total,
                    reason="Workspace changed since plan creation; replan required.",
                ),
            )

        start_index = persisted.next_step_index if persisted else 0
        selected_steps = list(persisted.selected_steps) if persisted else []
        completed_results: list[StepResult] = []

        if persisted:
            for index, step in enumerate(plan.steps[:start_index]):
                completed_results.append(
                    self._synthetic_success(
                        TaskStep(
                            step_id=step.step_id,
                            step_index=index,
                            title=step.title,
                            raw_response=step.raw_response,
                            declared_files=step.expected_files,
                            expected_verification=step.expected_verification,
                        ),
                        index,
                    )
                )

        limit = min(total, plan.max_steps, self.max_steps)
        session_results: list[SessionResult] = []

        session_engine = BoundedTaskSessionEngine(
            self.ctx,
            memory_engine=self.memory_engine,
            max_session_steps=1,
        )

        for _ in range(start_index, limit):
            observation = observe_repository(self.ctx)
            decision = self.planner.select_next_step(
                plan,
                observation,
                completed_results,
            )

            if decision.state is PlannerDecisionState.COMPLETED:
                result = AutonomousControllerResult(
                    plan_id=plan.plan_id,
                    status=SessionTerminalStatus.COMPLETED,
                    completed_steps=len(completed_results),
                    total_steps=total,
                    selected_steps=tuple(selected_steps),
                    session_results=tuple(session_results),
                    reason="All planner-selected steps completed.",
                )
                return self._finish(plan, result)

            if (
                decision.state is not PlannerDecisionState.READY
                or decision.selected_step is None
            ):
                result = AutonomousControllerResult(
                    plan_id=plan.plan_id,
                    status=SessionTerminalStatus.BLOCKED,
                    completed_steps=len(completed_results),
                    total_steps=total,
                    selected_steps=tuple(selected_steps),
                    session_results=tuple(session_results),
                    reason=decision.reason,
                )
                return self._finish(plan, result)

            step = decision.selected_step
            if step.step_id not in selected_steps:
                selected_steps.append(step.step_id)

            task_session = TaskSession(
                session_id=f"{plan.plan_id}_{step.step_id}",
                task_description=plan.goal.goal_text,
                max_steps=1,
                steps=(
                    TaskStep(
                        step_id=step.step_id,
                        step_index=0,
                        title=step.title,
                        raw_response=step.raw_response,
                        declared_files=step.expected_files,
                        expected_verification=step.expected_verification,
                        metadata={
                            "planner_selected": True,
                            "objective": step.objective,
                            "rationale": step.rationale,
                            "evidence_refs": step.evidence_refs,
                        },
                    ),
                ),
                created_at=plan.created_at or observation.branch,
                metadata={"plan_id": plan.plan_id},
            )

            session_result = session_engine.run_session(
                session=task_session,
                yes=yes,
                plan_summary_fn=plan_summary_fn,
                apply_fn=apply_fn,
                get_fingerprint_fn=get_fingerprint_fn,
                confirm_fn=confirm_fn,
                record_fn=record_fn,
                rollback_fn=rollback_fn,
            )
            session_results.append(session_result)

            if not session_result.step_results:
                result = AutonomousControllerResult(
                    plan_id=plan.plan_id,
                    status=session_result.status,
                    completed_steps=len(completed_results),
                    total_steps=total,
                    selected_steps=tuple(selected_steps),
                    session_results=tuple(session_results),
                    reason=session_result.reason or "Selected step produced no result.",
                )
                return self._finish(plan, result)

            step_result = session_result.step_results[0]
            completed_results.append(step_result)

            if not step_result.succeeded:
                result = AutonomousControllerResult(
                    plan_id=plan.plan_id,
                    status=session_result.status,
                    completed_steps=sum(r.succeeded for r in completed_results),
                    total_steps=total,
                    selected_steps=tuple(selected_steps),
                    session_results=tuple(session_results),
                    reason=(
                        session_result.reason
                        or step_result.error
                        or "Step did not succeed."
                    ),
                )
                return self._finish(plan, result)

            live_fp = (
                get_fingerprint_fn(self.ctx)
                if get_fingerprint_fn
                else observation.workspace_fingerprint
            )

            state_ok = self._save_state(
                plan,
                next_step_index=len(completed_results),
                completed_step_ids=[
                    result.step_id for result in completed_results
                ],
                selected_steps=selected_steps,
                workspace_fingerprint=live_fp,
                status="running",
            )

            if not state_ok:
                result = AutonomousControllerResult(
                    plan_id=plan.plan_id,
                    status=SessionTerminalStatus.BLOCKED,
                    completed_steps=len(completed_results),
                    total_steps=total,
                    selected_steps=tuple(selected_steps),
                    session_results=tuple(session_results),
                    reason="Autonomous checkpoint state could not be persisted; refusing to continue.",
                )
                return self._finish(plan, result)

        if len(plan.steps) > limit:
            return self._finish(
                plan,
                AutonomousControllerResult(
                    plan_id=plan.plan_id,
                    status=SessionTerminalStatus.MAX_STEPS_EXCEEDED,
                    completed_steps=len(completed_results),
                    total_steps=total,
                    selected_steps=tuple(selected_steps),
                    session_results=tuple(session_results),
                    reason=f"Autonomous controller limit reached ({limit} steps).",
                ),
            )

        return self._finish(
            plan,
            AutonomousControllerResult(
                plan_id=plan.plan_id,
                status=SessionTerminalStatus.COMPLETED,
                completed_steps=len(completed_results),
                total_steps=total,
                selected_steps=tuple(selected_steps),
                session_results=tuple(session_results),
                reason="All bounded planner-selected steps completed.",
            ),
        )
