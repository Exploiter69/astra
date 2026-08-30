"""Typed models for v1.5 evidence-grounded planning."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Optional


class PlanRisk(str, Enum):
    LOW = "low"
    REVIEW = "review"
    BLOCKED = "blocked"


class StepStatus(str, Enum):
    PROPOSED = "proposed"
    EVIDENCE_BACKED = "evidence_backed"
    BLOCKED = "blocked"
    READY = "ready"
    EXECUTING = "executing"
    VERIFIED = "verified"
    FAILED = "failed"
    RECOVERY_REQUIRED = "recovery_required"
    COMPLETED = "completed"


class PlannerDecisionState(str, Enum):
    READY = "ready"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    REPLAN_REQUIRED = "replan_required"


class EvidenceType(str, Enum):
    CONTRACT = "contract"
    INVARIANT = "invariant"
    SECURITY = "security"
    ARCHITECTURE = "architecture"
    VERIFIED_MEMORY = "verified_memory"
    REPO_FILE = "repo_file"
    GIT_STATUS = "git_status"
    PROJECT_PROFILE = "project_profile"


@dataclass(frozen=True)
class TaskGoal:
    goal_text: str
    affected_areas: tuple[str, ...] = ()
    explicit_constraints: tuple[str, ...] = ()
    requested_files: tuple[str, ...] = ()
    requested_verification: Optional[str] = None
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self):
        if not self.goal_text.strip():
            raise ValueError("goal_text must not be empty")
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))


@dataclass(frozen=True)
class RepositoryObservation:
    is_repo: bool
    branch: str
    head_commit: str
    has_uncommitted_changes: bool
    untracked_files: tuple[str, ...] = ()
    porcelain_status: str = ""
    project_profile: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    workspace_fingerprint: str = ""
    relevant_files: tuple[str, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "untracked_files", tuple(sorted(self.untracked_files)))
        object.__setattr__(self, "relevant_files", tuple(sorted(self.relevant_files)))
        object.__setattr__(self, "project_profile", MappingProxyType(dict(self.project_profile)))


@dataclass(frozen=True)
class PlanningEvidence:
    evidence_id: str
    source: str
    evidence_type: EvidenceType
    statement: str
    path: Optional[str] = None
    is_authoritative: bool = True
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))


@dataclass(frozen=True)
class PlannedStep:
    step_id: str
    order: int
    title: str
    objective: str
    rationale: str
    expected_files: tuple[str, ...] = ()
    evidence_refs: tuple[str, ...] = ()
    expected_verification: Optional[str] = None
    risk: PlanRisk = PlanRisk.LOW
    dependencies: tuple[str, ...] = ()
    status: StepStatus = StepStatus.PROPOSED
    raw_response: str = ""

    @property
    def is_executable(self):
        return bool(self.raw_response.strip())


@dataclass(frozen=True)
class PlanningDecision:
    state: PlannerDecisionState
    reason: str
    selected_step: Optional[PlannedStep] = None
    block_reason: Optional[str] = None


@dataclass(frozen=True)
class TaskPlan:
    plan_id: str
    goal: TaskGoal
    steps: tuple[PlannedStep, ...]
    evidence_collected: tuple[PlanningEvidence, ...]
    risk: PlanRisk = PlanRisk.LOW
    max_steps: int = 5
    created_at: str = ""
    fingerprint_at_creation: str = ""
    is_replanned: bool = False
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self):
        if not self.plan_id.strip():
            raise ValueError("plan_id must not be empty")
        if self.max_steps < 1:
            raise ValueError("max_steps must be >= 1")
        if len(self.steps) > self.max_steps:
            raise ValueError("steps exceed max_steps")
        object.__setattr__(self, "steps", tuple(self.steps))
        object.__setattr__(self, "evidence_collected", tuple(self.evidence_collected))
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))

    @property
    def is_blocked(self):
        return self.risk is PlanRisk.BLOCKED or not self.steps

    @property
    def is_executable(self):
        return bool(self.steps) and all(step.is_executable for step in self.steps)
