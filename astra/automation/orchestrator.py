"""ASTRA v1.8 bounded autonomous orchestration.

Coordinates goal normalization, repository observation, evidence collection,
bounded planning, controller execution, and at most one explicit replan.

This module never performs repository mutation directly. Mutation remains
authoritative through BoundedAutonomousController -> BoundedTaskSessionEngine
-> AutonomousTurnEngine.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional


@dataclass(frozen=True)
class AutonomousOrchestrationResult:
    """Authoritative result for one bounded orchestration cycle."""

    goal: str
    initial_plan_id: Optional[str]
    initial_status: str
    initial_completed_steps: int
    initial_total_steps: int
    replanned: bool = False
    replan_id: Optional[str] = None
    replan_status: Optional[str] = None
    replan_completed_steps: int = 0
    replan_total_steps: int = 0
    reason: str = ""

    @property
    def succeeded(self) -> bool:
        return (
            self.replan_status == "completed"
            or (
                not self.replanned
                and self.initial_status == "completed"
            )
        )


class BoundedAutonomousOrchestrator:
    """Run one bounded autonomous engineering orchestration."""

    def __init__(
        self,
        ctx: Any,
        memory_engine: Any = None,
        planner: Any = None,
        max_steps: int = 5,
    ):
        if max_steps < 1:
            raise ValueError("max_steps must be >= 1")

        self.ctx = ctx
        self.memory_engine = memory_engine
        self.planner = planner
        self.max_steps = min(int(max_steps), 10)

    def _components(self):
        """Load orchestration dependencies lazily to avoid import cycles."""
        from ..memory.manager import EngineeringMemoryEngine
        from ..memory.models import MemoryFilter
        from ..planning.autonomous import EvidenceGroundedPlanner
        from ..planning.evidence import EvidenceCollector
        from ..planning.normalizer import normalize_task_goal
        from ..planning.observation import observe_repository
        from .controller import BoundedAutonomousController

        memory = self.memory_engine
        if memory is None:
            memory = EngineeringMemoryEngine(self.ctx.storage)

        planner = self.planner
        if planner is None:
            planner = EvidenceGroundedPlanner(max_steps=self.max_steps)

        return (
            memory,
            planner,
            EvidenceCollector,
            normalize_task_goal,
            observe_repository,
            BoundedAutonomousController,
            MemoryFilter,
        )

    def run_goal(
        self,
        goal_text: str,
        *,
        executable_payloads: Optional[list[dict[str, Any]]] = None,
        replan_payloads: Optional[list[dict[str, Any]]] = None,
        yes: bool = False,
        plan_summary_fn: Optional[Callable[..., Any]] = None,
        apply_fn: Optional[Callable[..., Any]] = None,
        get_fingerprint_fn: Optional[Callable[..., str]] = None,
        confirm_fn: Optional[Callable[..., str]] = None,
        record_fn: Optional[Callable[..., Any]] = None,
        rollback_fn: Optional[Callable[..., Any]] = None,
    ) -> AutonomousOrchestrationResult:
        """Execute an explicitly bounded orchestration cycle.

        Replanning is allowed at most once and only after the initial run
        returns a non-success result. A replan requires caller-supplied
        executable payloads; this layer never invents replacement mutations.
        """
        (
            memory,
            planner,
            EvidenceCollector,
            normalize_task_goal,
            observe_repository,
            BoundedAutonomousController,
            _MemoryFilter,
        ) = self._components()

        cleaned_goal = str(goal_text).strip()
        if not cleaned_goal:
            return AutonomousOrchestrationResult(
                goal="",
                initial_plan_id=None,
                initial_status="blocked",
                initial_completed_steps=0,
                initial_total_steps=0,
                reason="Goal must not be empty.",
            )

        goal = normalize_task_goal(cleaned_goal)
        observation = observe_repository(self.ctx)
        collector = EvidenceCollector(memory_engine=memory)
        evidence = collector.collect_evidence(goal, observation)

        initial_plan = planner.create_plan(
            goal=goal,
            observation=observation,
            evidence=evidence,
            executable_payloads=executable_payloads,
        )

        controller = BoundedAutonomousController(
            self.ctx,
            memory_engine=memory,
            planner=planner,
            max_steps=self.max_steps,
        )

        initial_result = controller.run(
            initial_plan,
            yes=yes,
            plan_summary_fn=plan_summary_fn,
            apply_fn=apply_fn,
            get_fingerprint_fn=get_fingerprint_fn,
            confirm_fn=confirm_fn,
            record_fn=record_fn,
            rollback_fn=rollback_fn,
        )

        if initial_result.succeeded:
            return AutonomousOrchestrationResult(
                goal=cleaned_goal,
                initial_plan_id=initial_plan.plan_id,
                initial_status=initial_result.status.value,
                initial_completed_steps=initial_result.completed_steps,
                initial_total_steps=initial_result.total_steps,
                reason=initial_result.reason,
            )

        # Explicit one-shot replan boundary.
        if replan_payloads is None:
            return AutonomousOrchestrationResult(
                goal=cleaned_goal,
                initial_plan_id=initial_plan.plan_id,
                initial_status=initial_result.status.value,
                initial_completed_steps=initial_result.completed_steps,
                initial_total_steps=initial_result.total_steps,
                reason=(
                    f"{initial_result.reason}; no replan payloads supplied."
                    if initial_result.reason
                    else "Initial bounded execution did not succeed; no replan payloads supplied."
                ),
            )

        current_observation = observe_repository(self.ctx)
        fresh_evidence = collector.collect_evidence(
            goal,
            current_observation,
        )

        failure_reason = (
            initial_result.reason
            or initial_result.status.value
        )

        replanned = planner.replan(
            original_goal=goal,
            current_observation=current_observation,
            previous_plan=initial_plan,
            failed_step_index=max(initial_result.completed_steps, 0),
            failure_reason=failure_reason,
            evidence=fresh_evidence,
            executable_payloads=replan_payloads,
        )

        if replanned.is_replanned and replanned.is_blocked:
            return AutonomousOrchestrationResult(
                goal=cleaned_goal,
                initial_plan_id=initial_plan.plan_id,
                initial_status=initial_result.status.value,
                initial_completed_steps=initial_result.completed_steps,
                initial_total_steps=initial_result.total_steps,
                replanned=True,
                replan_id=replanned.plan_id,
                replan_status="blocked",
                replan_completed_steps=0,
                replan_total_steps=len(replanned.steps),
                reason=(
                    "Replan was generated but is blocked: "
                    f"{replanned.metadata.get('block_reason', 'blocked')}"
                ),
            )

        if not replanned.is_executable:
            return AutonomousOrchestrationResult(
                goal=cleaned_goal,
                initial_plan_id=initial_plan.plan_id,
                initial_status=initial_result.status.value,
                initial_completed_steps=initial_result.completed_steps,
                initial_total_steps=initial_result.total_steps,
                replanned=True,
                replan_id=replanned.plan_id,
                replan_status="blocked",
                replan_completed_steps=0,
                replan_total_steps=len(replanned.steps),
                reason=(
                    "Replan produced a dry-run plan without executable "
                    "raw_response payloads; execution stopped."
                ),
            )

        replan_result = controller.run(
            replanned,
            yes=yes,
            plan_summary_fn=plan_summary_fn,
            apply_fn=apply_fn,
            get_fingerprint_fn=get_fingerprint_fn,
            confirm_fn=confirm_fn,
            record_fn=record_fn,
            rollback_fn=rollback_fn,
        )

        return AutonomousOrchestrationResult(
            goal=cleaned_goal,
            initial_plan_id=initial_plan.plan_id,
            initial_status=initial_result.status.value,
            initial_completed_steps=initial_result.completed_steps,
            initial_total_steps=initial_result.total_steps,
            replanned=True,
            replan_id=replanned.plan_id,
            replan_status=replan_result.status.value,
            replan_completed_steps=replan_result.completed_steps,
            replan_total_steps=replan_result.total_steps,
            reason=replan_result.reason,
        )
