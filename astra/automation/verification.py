from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from ..execution.commands import run_safe_command
from ..security.command_policy import allowed_unattended


@dataclass(frozen=True)
class VerificationPlan:
    """Single ASTRA-owned verification candidate."""

    selected_command: Optional[str] = None
    candidates_considered: tuple[str, ...] = field(default_factory=tuple)
    has_candidate: bool = False


@dataclass(frozen=True)
class VerificationResult:
    """Outcome of the selected verification command."""

    executed: bool
    passed: bool
    command: Optional[str] = None
    output: Optional[str] = None
    reason: Optional[str] = None


def select_project_verification(project_profile: dict[str, Any]) -> VerificationPlan:
    """Select the first allow-listed verification candidate owned by ASTRA."""
    raw_candidates = project_profile.get("test_candidates", [])
    considered: list[str] = []

    for candidate in raw_candidates:
        if not isinstance(candidate, str):
            continue
        command = candidate.strip()
        if not command:
            continue
        considered.append(command)
        if allowed_unattended(command):
            return VerificationPlan(
                selected_command=command,
                candidates_considered=tuple(considered),
                has_candidate=True,
            )

    return VerificationPlan(
        selected_command=None,
        candidates_considered=tuple(considered),
        has_candidate=False,
    )


def execute_verification(
    plan: VerificationPlan,
    cwd: Path = Path("."),
    runner: Callable[[str, Path], tuple[bool, str]] = run_safe_command,
) -> VerificationResult:
    """Execute exactly one ASTRA-selected, allow-listed verification command."""
    if not plan.has_candidate or not plan.selected_command:
        return VerificationResult(
            executed=False,
            passed=False,
            reason="No approved verification candidate found in project profile.",
        )

    command = plan.selected_command
    if not allowed_unattended(command):
        return VerificationResult(
            executed=False,
            passed=False,
            command=command,
            reason=f"Security policy blocked unattended command: {command}",
        )

    ok, output = runner(command, cwd)
    if not ok:
        return VerificationResult(
            executed=True,
            passed=False,
            command=command,
            output=output,
            reason=f"Verification command failed: {command}",
        )

    return VerificationResult(
        executed=True,
        passed=True,
        command=command,
        output=output,
    )
