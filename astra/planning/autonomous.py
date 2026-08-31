"""Bounded evidence-grounded task planner."""

from __future__ import annotations

import hashlib
from typing import Any, Optional

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..automation.session_models import StepResult
from .models import (
    EvidenceType,
    PlanRisk,
    PlannedStep,
    PlannerDecisionState,
    PlanningDecision,
    PlanningEvidence,
    RepositoryObservation,
    StepStatus,
    TaskGoal,
    TaskPlan,
)

DEFAULT_MAX_PLAN_STEPS = 5
ABSOLUTE_MAX_PLAN_STEPS = 10


def generate_plan_id(goal_text, workspace_fingerprint, step_count, payload_signature=""):
    value = f"{goal_text.strip()}|{workspace_fingerprint}|{step_count}|{payload_signature}"
    return "plan_" + hashlib.sha256(value.encode()).hexdigest()[:16]


class EvidenceGroundedPlanner:
    """Planner only; never performs repository mutation."""

    def __init__(self, max_steps=DEFAULT_MAX_PLAN_STEPS):
        self.max_steps = max(1, min(int(max_steps), ABSOLUTE_MAX_PLAN_STEPS))

    def _blocked(self, goal, observation, evidence, reason, timestamp, is_replanned=False):
        return TaskPlan(
            plan_id=generate_plan_id(goal.goal_text, observation.workspace_fingerprint, 0, reason),
            goal=goal,
            steps=(),
            evidence_collected=tuple(evidence),
            risk=PlanRisk.BLOCKED,
            max_steps=self.max_steps,
            created_at=timestamp,
            fingerprint_at_creation=observation.workspace_fingerprint,
            is_replanned=is_replanned,
            metadata={"block_reason": reason},
        )

    def create_plan(
        self,
        goal: TaskGoal,
        observation: RepositoryObservation,
        evidence: list[PlanningEvidence],
        executable_payloads: Optional[list[dict[str, Any]]] = None,
        timestamp: str = "",
    ) -> TaskPlan:
        if observation.untracked_files:
            return self._blocked(goal, observation, evidence, "untracked_files_present", timestamp)

        candidates = tuple(
            str(x).strip()
            for x in observation.project_profile.get("test_candidates", ())
            if str(x).strip()
        )
        if not candidates:
            return self._blocked(goal, observation, evidence, "no_verification_candidates", timestamp)

        verification = goal.requested_verification or candidates[0]
        steps = []

        if executable_payloads is not None:
            for index, payload in enumerate(executable_payloads[: self.max_steps], 1):
                if not isinstance(payload, dict):
                    continue

                raw = payload.get("raw_response", payload.get("patch", payload.get("response", "")))
                if not isinstance(raw, str):
                    raw = str(raw)

                files = tuple(
                    str(x).replace("\\", "/").strip()
                    for x in payload.get("files", ())
                    if str(x).strip()
                )
                deps = tuple(
                    str(x)
                    for x in payload.get(
                        "dependencies",
                        () if index == 1 else (f"step_{index - 1}",),
                    )
                )
                step_id = str(payload.get("step_id", f"step_{index}")).strip() or f"step_{index}"
                title = str(payload.get("title", f"Step {index}")).strip() or f"Step {index}"

                refs = tuple(
                    item.evidence_id
                    for item in evidence
                    if item.evidence_type is EvidenceType.CONTRACT
                    or item.path in files
                )

                steps.append(
                    PlannedStep(
                        step_id=step_id,
                        order=index,
                        title=title,
                        objective=str(payload.get("objective", f"Execute supplied artifact for {title}")),
                        rationale=str(payload.get("rationale", "Explicit executable payload supplied by caller.")),
                        expected_files=files,
                        evidence_refs=refs,
                        expected_verification=str(payload.get("verification", verification)).strip(),
                        risk=PlanRisk.LOW if refs else PlanRisk.REVIEW,
                        dependencies=deps,
                        status=StepStatus.READY if index == 1 else StepStatus.PROPOSED,
                        raw_response=raw,
                    )
                )

            if not steps:
                return self._blocked(goal, observation, evidence, "no_executable_steps", timestamp)

            signature = "|".join(f"{x.step_id}:{x.raw_response}" for x in steps)
            return TaskPlan(
                plan_id=generate_plan_id(goal.goal_text, observation.workspace_fingerprint, len(steps), signature),
                goal=goal,
                steps=tuple(steps),
                evidence_collected=tuple(evidence),
                risk=PlanRisk.LOW if evidence else PlanRisk.REVIEW,
                max_steps=self.max_steps,
                created_at=timestamp,
                fingerprint_at_creation=observation.workspace_fingerprint,
                metadata={"mode": "executable"},
            )

        targets = sorted(set(goal.requested_files or goal.affected_areas))[: self.max_steps]
        if not targets:
            targets = ["repository"]

        for index, target in enumerate(targets, 1):
            refs = tuple(
                item.evidence_id
                for item in evidence
                if item.evidence_type in {
                    EvidenceType.CONTRACT,
                    EvidenceType.INVARIANT,
                    EvidenceType.SECURITY,
                    EvidenceType.VERIFIED_MEMORY,
                }
            )
            steps.append(
                PlannedStep(
                    step_id=f"step_{index}",
                    order=index,
                    title=f"Analyze {target}",
                    objective=f"Inspect repository evidence relevant to {target} before proposing mutation.",
                    rationale="Deterministic dry-run planning from current repository evidence.",
                    expected_files=(target,) if target.endswith(".py") else (),
                    evidence_refs=refs,
                    expected_verification=verification,
                    risk=PlanRisk.LOW if refs else PlanRisk.REVIEW,
                    dependencies=(f"step_{index - 1}",) if index > 1 else (),
                    status=StepStatus.EVIDENCE_BACKED if refs else StepStatus.PROPOSED,
                )
            )

        signature = "|".join(x.step_id for x in steps)
        return TaskPlan(
            plan_id=generate_plan_id(goal.goal_text, observation.workspace_fingerprint, len(steps), signature),
            goal=goal,
            steps=tuple(steps),
            evidence_collected=tuple(evidence),
            risk=PlanRisk.LOW if evidence else PlanRisk.REVIEW,
            max_steps=self.max_steps,
            created_at=timestamp,
            fingerprint_at_creation=observation.workspace_fingerprint,
            metadata={"mode": "dry_run"},
        )

    def select_next_step(self, plan, current_observation, executed_results):
        if plan.is_blocked:
            return PlanningDecision(
                PlannerDecisionState.BLOCKED,
                "Plan is blocked.",
                block_reason=str(plan.metadata.get("block_reason", "plan_blocked")),
            )

        if not executed_results and current_observation.workspace_fingerprint != plan.fingerprint_at_creation:
            return PlanningDecision(
                PlannerDecisionState.BLOCKED,
                "Workspace changed since plan creation.",
                block_reason="stale_workspace",
            )

        if current_observation.untracked_files:
            return PlanningDecision(
                PlannerDecisionState.BLOCKED,
                "Untracked files are present.",
                block_reason="untracked_files_present",
            )

        if len(executed_results) >= len(plan.steps):
            return PlanningDecision(
                PlannerDecisionState.COMPLETED,
                "All planned steps are complete.",
            )

        candidate = plan.steps[len(executed_results)]

        for dep in candidate.dependencies:
            result = next((x for x in executed_results if x.step_id == dep), None)
            if result is None or not result.succeeded:
                return PlanningDecision(
                    PlannerDecisionState.BLOCKED,
                    f"Dependency '{dep}' is not satisfied.",
                    block_reason="dependency_unsatisfied",
                )

        if not candidate.is_executable:
            return PlanningDecision(
                PlannerDecisionState.BLOCKED,
                "Selected step has no executable raw_response.",
                selected_step=candidate,
                block_reason="missing_raw_response",
            )

        if not candidate.expected_verification:
            return PlanningDecision(
                PlannerDecisionState.BLOCKED,
                "Selected step has no verification candidate.",
                selected_step=candidate,
                block_reason="missing_verification",
            )

        return PlanningDecision(
            PlannerDecisionState.READY,
            f"Step {candidate.order} is ready.",
            selected_step=candidate,
        )

    def replan(
        self,
        original_goal,
        current_observation,
        previous_plan,
        failed_step_index,
        failure_reason,
        evidence,
        executable_payloads=None,
        timestamp="",
    ):
        if previous_plan.is_replanned:
            return self._blocked(
                original_goal,
                current_observation,
                evidence,
                "replan_limit_exceeded",
                timestamp,
                is_replanned=True,
            )

        statement = f"Previous step {failed_step_index + 1} failed: {failure_reason}"
        failure_evidence = PlanningEvidence(
            "ev_fail_" + __import__("hashlib").sha256(statement.encode()).hexdigest()[:12],
            "previous_plan_execution",
            EvidenceType.GIT_STATUS,
            statement,
        )

        fresh = self.create_plan(
            original_goal,
            current_observation,
            list(evidence) + [failure_evidence],
            executable_payloads=executable_payloads,
            timestamp=timestamp,
        )

        return TaskPlan(
            plan_id=f"{fresh.plan_id}_replanned",
            goal=fresh.goal,
            steps=fresh.steps,
            evidence_collected=fresh.evidence_collected,
            risk=fresh.risk,
            max_steps=fresh.max_steps,
            created_at=fresh.created_at,
            fingerprint_at_creation=current_observation.workspace_fingerprint,
            is_replanned=True,
            metadata={
                "source_plan_id": previous_plan.plan_id,
                "failure": failure_reason,
            },
        )
