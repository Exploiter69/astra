
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Optional

from .decisions import TurnResult, TurnStatus


class SessionLifecycleState(str, Enum):
    PENDING = "pending"
    READY = "ready"
    WAITING_CONFIRMATION = "waiting_confirmation"
    RUNNING_STEP = "running_step"
    VERIFYING_STEP = "verifying_step"
    STEP_SUCCEEDED = "step_succeeded"
    STEP_FAILED = "step_failed"
    RECOVERY_REQUIRED = "recovery_required"
    COMPLETED = "completed"
    BLOCKED = "blocked"


class SessionTerminalStatus(str, Enum):
    COMPLETED = "completed"
    FAILED = "failed"
    RECOVERY_REQUIRED = "recovery_required"
    BLOCKED = "blocked"
    STOPPED_BY_USER = "stopped_by_user"
    MAX_STEPS_EXCEEDED = "max_steps_exceeded"


@dataclass(frozen=True)
class TaskStep:
    step_id: str
    step_index: int
    title: str
    raw_response: str
    declared_files: tuple[str, ...] = ()
    expected_verification: Optional[str] = None
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if not self.step_id.strip():
            raise ValueError("step_id must not be empty")
        if not self.title.strip():
            raise ValueError("title must not be empty")
        if not self.raw_response.strip():
            raise ValueError("raw_response must not be empty")
        object.__setattr__(self, "declared_files", tuple(str(x).strip() for x in self.declared_files if str(x).strip()))
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))


@dataclass(frozen=True)
class StepResult:
    step_id: str
    step_index: int
    turn_result: TurnResult
    workspace_fingerprint_before: str = ""
    workspace_fingerprint_after: str = ""
    error: Optional[str] = None

    @property
    def succeeded(self) -> bool:
        return self.turn_result.status is TurnStatus.SUCCEEDED


@dataclass(frozen=True)
class TaskSession:
    session_id: str
    task_description: str
    max_steps: int
    steps: tuple[TaskStep, ...]
    created_at: str
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if not self.session_id.strip():
            raise ValueError("session_id must not be empty")
        if self.max_steps < 1:
            raise ValueError("max_steps must be >= 1")
        if not self.created_at.strip():
            raise ValueError("created_at must not be empty")
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))


@dataclass(frozen=True)
class SessionResult:
    session_id: str
    status: SessionTerminalStatus
    lifecycle_state: SessionLifecycleState
    total_steps: int
    completed_steps: int
    failed_step_index: Optional[int] = None
    recovery_required: bool = False
    step_results: tuple[StepResult, ...] = ()
    memory_context_used: Optional[str] = None
    initial_workspace_fingerprint: str = ""
    final_workspace_fingerprint: str = ""
    reason: Optional[str] = None
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "step_results", tuple(self.step_results))
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))

    @property
    def is_completed(self) -> bool:
        return (
            self.status is SessionTerminalStatus.COMPLETED
            and self.lifecycle_state is SessionLifecycleState.COMPLETED
            and self.total_steps > 0
            and self.completed_steps == self.total_steps
            and not self.recovery_required
        )
