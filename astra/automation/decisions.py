from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Optional


class TurnLifecycleState(str, Enum):
    """Lifecycle states for one autonomous turn."""

    READY = "ready"
    BLOCKED = "blocked"
    WAITING_CONFIRMATION = "waiting_confirmation"
    APPLYING = "applying"
    VERIFYING = "verifying"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    RECOVERY_REQUIRED = "recovery_required"


class TurnStatus(str, Enum):
    """Terminal outcome of one autonomous turn."""

    SUCCEEDED = "succeeded"
    FAILED = "failed"
    RECOVERY_REQUIRED = "recovery_required"
    BLOCKED = "blocked"
    STOPPED_BY_USER = "stopped_by_user"
    NO_MUTATION = "no_mutation"


class BlockReason(str, Enum):
    """Reason a turn cannot safely continue."""

    EMPTY_RESPONSE = "empty_response"
    STALE_WORKSPACE = "stale_workspace"
    NO_ACTIONABLE_CHANGES = "no_actionable_changes"
    HIGH_RISK_COMMANDS = "high_risk_commands"
    NO_VERIFICATION_CANDIDATE = "no_verification_candidate"
    UNTRACKED_FILES_PRESENT = "untracked_files_present"
    CONFIRMATION_REQUIRED = "confirmation_required"
    CHECKPOINT_FAILED = "checkpoint_failed"
    CHECKPOINT_REF_MISSING = "checkpoint_ref_missing"
    APPLY_CHECK_FAILED = "apply_check_failed"
    APPLY_FAILED = "apply_failed"
    SYNTAX_PREFLIGHT_FAILED = "syntax_preflight_failed"
    NO_MUTATION_OBSERVED = "no_mutation_observed"
    USER_ABORTED = "user_aborted"


@dataclass(frozen=True)
class TurnDecision:
    """Immutable preflight decision."""

    lifecycle_state: TurnLifecycleState
    can_proceed: bool
    reason: str
    block_reason: Optional[BlockReason] = None
    requires_confirmation: bool = True
    risk_level: str = "low"


@dataclass(frozen=True)
class ApplyResult:
    """Immutable outcome of the validated mutation phase."""

    success: bool
    mutation_attempted: bool = False
    checkpoint_created: bool = False
    checkpoint_ref: Optional[str] = None
    error: Optional[str] = None
    block_reason: Optional[BlockReason] = None


@dataclass(frozen=True)
class TurnResult:
    """Immutable structured result for one autonomous turn."""

    status: TurnStatus
    lifecycle_state: TurnLifecycleState
    applied: bool = False
    mutation_attempted: bool = False
    checkpoint_created: bool = False
    checkpoint_ref: Optional[str] = None
    verification_passed: Optional[bool] = None
    verification_executed: bool = False
    verification_command: Optional[str] = None
    verification_output: Optional[str] = None
    rollback_attempted: bool = False
    rollback_succeeded: Optional[bool] = None
    rollback_message: Optional[str] = None
    failure_reason: Optional[str] = None
    recovery_prompt: Optional[str] = None
    workspace_fingerprint_before: str = ""
    workspace_fingerprint_after: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))
