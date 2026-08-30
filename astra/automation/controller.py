"""v1.6 bounded autonomous execution controller.

This layer selects exactly one planner-approved step at a time and delegates
all mutation/verification/recovery to the existing v1.4 turn/session engines.
It never executes commands itself and never grants execution authority.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from ..memory.manager import EngineeringMemoryEngine
from ..planning.models import TaskPlan
from ..planning.observation import observe_repository
from ..planning.autonomous import EvidenceGroundedPlanner
from .decomposition import DEFAULT_MAX_STEPS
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
    """Authoritative result for one bounded autonomous controller run."""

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
    """Planner-driven bounded controller built on existing ASTRA primitives."""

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

    def _record_state(
        self,
        plan: TaskPlan,
        result: AutonomousControllerResult,
    ) -> bool:
        storage = getattr(self.ctx, "storage", None)
        save_state = getattr(storage, "save_state", None)
        if not callable(save_state):
            return False

        try:
            save_state(
                "autonomous-run",
                result.succeeded,
                autonomous_run={
                    "plan_id": plan.plan_id,
                    "status": result.status.value,
                    "completed_steps": result.completed_steps,
                    "total_steps": result.total_steps,
                    "selected_steps": list(result.selected_steps),
                    "reason": result.reason,
                },
            )
            return True
        except Exception:
            return False

    def run(
        self,
        plan: TaskPlan,
        yes: bool = False,
        plan_summary_fn: Optional[Callable[[Any, str], tuple[Any, dict[str, Any]]] ] = None,
        apply_fn: Optional[Callable[[Any, str, Any], Any]] = None,
        get_fingerprint_fn: Optional[Callable[[Any], str]] = None,
        confirm_fn: Optional[Callable[[str], str]] = None,
        record_fn: Optional[Callable[..., Any]] = None,
        rollback_fn: Optional[Callable[..., Any]] = None,
    ) -> AutonomousControllerResult:
        """Execute planner-selected steps one at a time.

        The controller is strictly bounded by min(plan.max_steps, controller
        max_steps, number of declared plan steps). It stops on the first block,
        failure, user refusal, or recovery requirement.
        """
        total = len(plan.steps)

        if plan.is_blocked:
            result = AutonomousControllerResult(
                plan_id=plan.plan_id,
                status=SessionTerminalStatus.BLOCKED,
                completed_steps=0,
                total_steps=total,
                reason=(
                    "Task plan is blocked: "
                    f"{plan.metadata.get('block_reason', 'blocked')}"
                ),
            )
            return self._finish(plan, result)

        if not plan.is_executable:
            result = AutonomousControllerResult(
                plan_id=plan.plan_id,
                status=SessionTerminalStatus.BLOCKED,
                completed_steps=0,
                total_steps=total,
                reason="Task plan contains non-executable dry-run steps.",
            )
            return self._finish(plan, result)

        observation = observe_repository(self.ctx)
        if (
            plan.fingerprint_at_creation
            and observation.workspace_fingerprint != plan.fingerprint_at_creation
        ):
            result = AutonomousControllerResult(
                plan_id=plan.plan_id,
                status=SessionTerminalStatus.BLOCKED,
                completed_steps=0,
                total_steps=total,
                reason="Workspace changed since plan creation; replan required.",
            )
            return self._finish(plan, result)

        completed_results: list[StepResult] = []
        session_results: list[SessionResult] = []
        selected_steps: list[str] = []

        limit = min(total, plan.max_steps, self.max_steps)
        session_engine = BoundedTaskSessionEngine(
            self.ctx,
            memory_engine=self.memory_engine,
            max_session_steps=1,
        )

        for _ in range(limit):
            observation = observe_repository(self.ctx)
            decision = self.planner.select_next_step(
                plan,
                observation,
                completed_results,
            )

            if decision.state.name == "COMPLETED":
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

            if decision.state.name != "READY" or decision.selected_step is None:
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
                status = session_result.status
                reason = session_result.reason or step_result.error or "Step did not succeed."
                result = AutonomousControllerResult(
                    plan_id=plan.plan_id,
                    status=status,
                    completed_steps=sum(r.succeeded for r in completed_results),
                    total_steps=total,
                    selected_steps=tuple(selected_steps),
                    session_results=tuple(session_results),
                    reason=reason,
                )
                return self._finish(plan, result)

        if len(plan.steps) > limit:
            result = AutonomousControllerResult(
                plan_id=plan.plan_id,
                status=SessionTerminalStatus.MAX_STEPS_EXCEEDED,
                completed_steps=sum(r.succeeded for r in completed_results),
                total_steps=total,
                selected_steps=tuple(selected_steps),
                session_results=tuple(session_results),
                reason=f"Autonomous controller limit reached ({limit} steps).",
            )
            return self._finish(plan, result)

        result = AutonomousControllerResult(
            plan_id=plan.plan_id,
            status=SessionTerminalStatus.COMPLETED,
            completed_steps=sum(r.succeeded for r in completed_results),
            total_steps=total,
            selected_steps=tuple(selected_steps),
            session_results=tuple(session_results),
            reason="All bounded planner-selected steps completed.",
        )
        return self._finish(plan, result)

    def _finish(
        self,
        plan: TaskPlan,
        result: AutonomousControllerResult,
    ) -> AutonomousControllerResult:
        recorded = self._record_state(plan, result)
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
