"""ASTRA v1.9 bounded autonomous engineering cycle.

Final bounded orchestration layer:
plan -> execute -> verify/recover -> one replan -> final result.

This module does not mutate the repository directly. Mutation authority remains:
BoundedAutonomousController -> BoundedTaskSessionEngine -> AutonomousTurnEngine.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

from ..automation.orchestrator import (
    AutonomousOrchestrationResult,
    BoundedAutonomousOrchestrator,
)


class AutonomousCycleState(str, Enum):
    """Explicit lifecycle state for one bounded engineering cycle."""

    PLANNING = "planning"
    EXECUTING = "executing"
    VERIFYING = "verifying"
    RECOVERING = "recovering"
    REPLANNING = "replanning"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class AutonomousRecoveryBundle:
    """Model-ready failure context with no execution authority."""

    goal: str
    initial_plan_id: Optional[str]
    initial_status: str
    replan_id: Optional[str]
    replan_status: Optional[str]
    reason: str
    git_status: str = ""

    def render(self) -> str:
        return "\n".join(
            [
                "# ASTRA AUTONOMOUS RECOVERY BUNDLE",
                "",
                "This bundle is informational only.",
                "It never grants execution authority.",
                "",
                f"Goal: {self.goal}",
                f"Initial Plan: {self.initial_plan_id}",
                f"Initial Status: {self.initial_status}",
                f"Replan ID: {self.replan_id}",
                f"Replan Status: {self.replan_status}",
                "",
                "## Failure",
                "",
                self.reason or "Unknown autonomous cycle failure.",
                "",
                "## Git Status",
                "",
                self.git_status or "Unavailable.",
                "",
                "## Required Next Action",
                "",
                "Inspect the failure, produce a corrected executable artifact, "
                "and run it through ASTRA's existing bounded execution gates.",
            ]
        )


@dataclass(frozen=True)
class AutonomousCycleResult:
    """Authoritative final result for one bounded autonomous engineering cycle."""

    goal: str
    state: AutonomousCycleState
    orchestration: AutonomousOrchestrationResult
    recovery_bundle: Optional[AutonomousRecoveryBundle] = None

    @property
    def succeeded(self) -> bool:
        return self.state is AutonomousCycleState.COMPLETED

    @property
    def replanned(self) -> bool:
        return self.orchestration.replanned


def parse_cycle_input(
    source: str,
) -> tuple[str, Optional[list[dict[str, Any]]], Optional[list[dict[str, Any]]]]:
    """Parse plain goal or JSON cycle manifest deterministically."""
    cleaned = source.strip()
    if not cleaned:
        return "", None, None

    if not (cleaned.startswith("{") and cleaned.endswith("}")):
        return cleaned, None, None

    try:
        payload = json.loads(cleaned)
    except (TypeError, ValueError):
        return cleaned, None, None

    if not isinstance(payload, dict):
        return cleaned, None, None

    goal = str(payload.get("goal", "")).strip() or cleaned

    steps = payload.get("steps")
    executable_steps = steps if isinstance(steps, list) else None

    replan_steps = payload.get("replan_steps")
    executable_replan_steps = (
        replan_steps if isinstance(replan_steps, list) else None
    )

    return goal, executable_steps, executable_replan_steps


class BoundedAutonomousEngineeringCycle:
    """Final bounded facade over ASTRA's existing planning/orchestration stack."""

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
        self.max_steps = min(int(max_steps), 10)

        self.orchestrator = BoundedAutonomousOrchestrator(
            ctx,
            memory_engine=memory_engine,
            planner=planner,
            max_steps=self.max_steps,
        )

    def _git_status(self) -> str:
        try:
            from .orchestrator import BoundedAutonomousOrchestrator as _
            from ..core.legacy import _project_profile_final_35

            _ = _project_profile_final_35
        except Exception:
            pass

        git = getattr(getattr(self.ctx, "env", None), "git", None)
        if git is None:
            return ""

        try:
            return str(git.status_porcelain() or "")
        except Exception:
            return ""

    def _recovery_bundle(
        self,
        goal: str,
        result: AutonomousOrchestrationResult,
    ) -> AutonomousRecoveryBundle:
        return AutonomousRecoveryBundle(
            goal=goal,
            initial_plan_id=result.initial_plan_id,
            initial_status=result.initial_status,
            replan_id=result.replan_id,
            replan_status=result.replan_status,
            reason=result.reason,
            git_status=self._git_status(),
        )

    def run(
        self,
        goal_text: str,
        *,
        executable_payloads: Optional[list[dict[str, Any]]] = None,
        replan_payloads: Optional[list[dict[str, Any]]] = None,
        yes: bool = False,
        plan_summary_fn: Any = None,
        apply_fn: Any = None,
        get_fingerprint_fn: Any = None,
        confirm_fn: Any = None,
        record_fn: Any = None,
        rollback_fn: Any = None,
    ) -> AutonomousCycleResult:
        """Run exactly one bounded cycle with at most one replan."""
        goal = str(goal_text).strip()

        if not goal:
            empty = AutonomousOrchestrationResult(
                goal="",
                initial_plan_id=None,
                initial_status="blocked",
                initial_completed_steps=0,
                initial_total_steps=0,
                reason="Goal must not be empty.",
            )
            return AutonomousCycleResult(
                goal="",
                state=AutonomousCycleState.BLOCKED,
                orchestration=empty,
            )

        result = self.orchestrator.run_goal(
            goal,
            executable_payloads=executable_payloads,
            replan_payloads=replan_payloads,
            yes=yes,
            plan_summary_fn=plan_summary_fn,
            apply_fn=apply_fn,
            get_fingerprint_fn=get_fingerprint_fn,
            confirm_fn=confirm_fn,
            record_fn=record_fn,
            rollback_fn=rollback_fn,
        )

        if result.succeeded:
            return AutonomousCycleResult(
                goal=goal,
                state=AutonomousCycleState.COMPLETED,
                orchestration=result,
            )

        status = result.replan_status or result.initial_status

        if status == "recovery_required":
            state = AutonomousCycleState.RECOVERING
        elif status == "blocked":
            state = AutonomousCycleState.BLOCKED
        elif result.replanned:
            state = AutonomousCycleState.REPLANNING
        else:
            state = AutonomousCycleState.FAILED

        bundle = self._recovery_bundle(goal, result)

        return AutonomousCycleResult(
            goal=goal,
            state=state,
            orchestration=result,
            recovery_bundle=bundle,
        )
