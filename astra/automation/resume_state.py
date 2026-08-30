"""Persistent, fail-closed state for bounded autonomous runs."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AutonomousRunState:
    """Recovery metadata only; never execution authority."""

    plan_id: str
    next_step_index: int
    completed_step_ids: tuple[str, ...] = ()
    selected_steps: tuple[str, ...] = ()
    workspace_fingerprint: str = ""
    plan_fingerprint: str = ""
    status: str = "running"
    recovery_required: bool = False
    reason: str = ""
    updated_at: str = ""
    schema_version: int = 1

    def __post_init__(self) -> None:
        if not self.plan_id.strip():
            raise ValueError("plan_id must not be empty")
        if self.next_step_index < 0:
            raise ValueError("next_step_index must be >= 0")
        if self.schema_version != 1:
            raise ValueError("unsupported autonomous run state schema")
        object.__setattr__(
            self,
            "completed_step_ids",
            tuple(dict.fromkeys(str(x) for x in self.completed_step_ids)),
        )
        object.__setattr__(
            self,
            "selected_steps",
            tuple(dict.fromkeys(str(x) for x in self.selected_steps)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "plan_id": self.plan_id,
            "next_step_index": self.next_step_index,
            "completed_step_ids": list(self.completed_step_ids),
            "selected_steps": list(self.selected_steps),
            "workspace_fingerprint": self.workspace_fingerprint,
            "plan_fingerprint": self.plan_fingerprint,
            "status": self.status,
            "recovery_required": self.recovery_required,
            "reason": self.reason,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AutonomousRunState":
        if not isinstance(data, dict):
            raise ValueError("autonomous run state must be a mapping")

        return cls(
            plan_id=str(data["plan_id"]),
            next_step_index=int(data["next_step_index"]),
            completed_step_ids=tuple(data.get("completed_step_ids", ())),
            selected_steps=tuple(data.get("selected_steps", ())),
            workspace_fingerprint=str(data.get("workspace_fingerprint", "")),
            plan_fingerprint=str(data.get("plan_fingerprint", "")),
            status=str(data.get("status", "running")),
            recovery_required=bool(data.get("recovery_required", False)),
            reason=str(data.get("reason", "")),
            updated_at=str(data.get("updated_at", "")),
            schema_version=int(data.get("schema_version", 1)),
        )
