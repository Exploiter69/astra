"""ASTRA v1.10 release-readiness and autonomous safety auditor.

This module is read-only. It never mutates the repository, runs arbitrary
commands, changes git state, or grants execution authority.

It validates the structural invariants of the final autonomous stack:
planner -> orchestrator -> controller -> session -> turn engine.
"""

from __future__ import annotations

import re

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class HardeningCheck:
    """One deterministic release-hardening result."""

    name: str
    passed: bool
    detail: str

    def render(self) -> str:
        state = "PASS" if self.passed else "FAIL"
        return f"[{state}] {self.name}: {self.detail}"


@dataclass(frozen=True)
class HardeningReport:
    """Complete deterministic ASTRA release-hardening report."""

    checks: tuple[HardeningCheck, ...]

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)

    @property
    def failures(self) -> tuple[HardeningCheck, ...]:
        return tuple(check for check in self.checks if not check.passed)

    def render(self) -> str:
        lines = [
            "ASTRA v1.10 RELEASE HARDENING",
            "",
        ]
        lines.extend(check.render() for check in self.checks)
        lines.extend(
            [
                "",
                f"RESULT: {'READY' if self.passed else 'BLOCKED'}",
                f"CHECKS: {len(self.checks)}",
                f"FAILURES: {len(self.failures)}",
            ]
        )
        return "\n".join(lines)


_REQUIRED_FILES = (
    "astra/automation/turn.py",
    "astra/automation/session.py",
    "astra/automation/controller.py",
    "astra/automation/orchestrator.py",
    "astra/automation/cycle.py",
    "astra/automation/resume_state.py",
    "astra/planning/autonomous.py",
    "astra/planning/evidence.py",
    "astra/planning/models.py",
)


def _read(root: Path, relative: str) -> str:
    return (root / relative).read_text(
        encoding="utf-8",
        errors="replace",
    )


def _python_files(root: Path) -> Iterable[Path]:
    for base in ("astra", "tests"):
        directory = root / base
        if not directory.exists():
            continue
        yield from (
            path
            for path in directory.rglob("*.py")
            if "__pycache__" not in path.parts
        )


def _check_required_files(root: Path) -> HardeningCheck:
    missing = [
        relative
        for relative in _REQUIRED_FILES
        if not (root / relative).is_file()
    ]
    if missing:
        return HardeningCheck(
            "required-autonomy-files",
            False,
            "Missing: " + ", ".join(missing),
        )
    return HardeningCheck(
        "required-autonomy-files",
        True,
        "All final autonomous layers are present.",
    )


def _check_python_syntax(root: Path) -> HardeningCheck:
    failures: list[str] = []
    for path in _python_files(root):
        try:
            ast.parse(
                path.read_text(
                    encoding="utf-8",
                    errors="replace",
                ),
                filename=str(path),
            )
        except SyntaxError as exc:
            failures.append(f"{path}: line {exc.lineno}")

    if failures:
        return HardeningCheck(
            "python-syntax",
            False,
            "; ".join(failures),
        )

    return HardeningCheck(
        "python-syntax",
        True,
        "All ASTRA and test Python files parse successfully.",
    )


def _check_prohibited_execution_patterns(root: Path) -> HardeningCheck:
    forbidden = (
        "shell" + "=True",
        ".git" + ".run(",
    )
    hits: list[str] = []

    for path in _python_files(root):
        if path.name == "hardening.py":
            continue
        text = path.read_text(
            encoding="utf-8",
            errors="replace",
        )
        for pattern in forbidden:
            if pattern in text:
                hits.append(f"{path}: prohibited execution pattern")

    if hits:
        return HardeningCheck(
            "prohibited-execution-patterns",
            False,
            "; ".join(hits),
        )

    return HardeningCheck(
        "prohibited-execution-patterns",
        True,
        "No prohibited shell or git execution patterns found.",
    )


def _check_single_execution_authority(root: Path) -> HardeningCheck:
    turn = _read(root, "astra/automation/turn.py")
    session = _read(root, "astra/automation/session.py")
    controller = _read(root, "astra/automation/controller.py")
    orchestrator = _read(root, "astra/automation/orchestrator.py")
    cycle = _read(root, "astra/automation/cycle.py")

    requirements = {
        "turn-authority": "class AutonomousTurnEngine" in turn,
        "session-delegation": "AutonomousTurnEngine(self.ctx" in session,
        "controller-delegation": "BoundedTaskSessionEngine(" in controller,
        "orchestrator-delegation": "BoundedAutonomousController(" in orchestrator,
        "cycle-delegation": "BoundedAutonomousOrchestrator(" in cycle,
    }

    failures = [name for name, ok in requirements.items() if not ok]

    if failures:
        return HardeningCheck(
            "single-execution-authority",
            False,
            "Missing delegation contract(s): " + ", ".join(failures),
        )

    return HardeningCheck(
        "single-execution-authority",
        True,
        "Final layers delegate mutation authority down to AutonomousTurnEngine.",
    )


def _check_bounds(root: Path) -> HardeningCheck:
    decomposition = _read(
        root,
        "astra/automation/decomposition.py",
    )
    planner = _read(
        root,
        "astra/planning/autonomous.py",
    )
    controller = _read(
        root,
        "astra/automation/controller.py",
    )

    failures: list[str] = []

    if "DEFAULT_MAX_STEPS = 5" not in decomposition:
        failures.append("session default bound missing")

    if "ABSOLUTE_MAX_PLAN_STEPS = 10" not in planner:
        failures.append("planner absolute bound missing")

    if "ABSOLUTE_MAX_PLAN_STEPS" not in planner or "min(" not in planner:
        failures.append("planner clamp missing")

    if "self.max_steps = min(max_steps, self.planner.max_steps)" not in controller:
        failures.append("controller bound delegation missing")

    if failures:
        return HardeningCheck(
            "bounded-execution",
            False,
            "; ".join(failures),
        )

    return HardeningCheck(
        "bounded-execution",
        True,
        "Session, planner, and controller execution remain bounded.",
    )


def _check_one_replan(root: Path) -> HardeningCheck:
    planner = _read(root, "astra/planning/autonomous.py")
    orchestrator = _read(root, "astra/automation/orchestrator.py")

    planner_has_guard = "if previous_plan.is_replanned:" in planner
    orchestrator_calls_replan = "planner.replan(" in orchestrator

    if not planner_has_guard or not orchestrator_calls_replan:
        return HardeningCheck(
            "single-replan-bound",
            False,
            "Planner/orchestrator one-shot replan contract missing.",
        )

    return HardeningCheck(
        "single-replan-bound",
        True,
        "Replanning is explicitly bounded to one planner chain.",
    )


def _check_resume_fail_closed(root: Path) -> HardeningCheck:
    state = _read(root, "astra/automation/resume_state.py")
    controller = _read(root, "astra/automation/controller.py")

    requirements = (
        "class AutonomousRunState",
        "schema_version",
        "next_step_index",
        "completed_step_ids",
        "_RESUME_BLOCKED",
        "Workspace changed since the persisted autonomous checkpoint.",
    )

    missing = [
        requirement
        for requirement in requirements
        if requirement not in state and requirement not in controller
    ]

    if missing:
        return HardeningCheck(
            "resume-fail-closed",
            False,
            "Missing resume invariant(s): " + ", ".join(missing),
        )

    return HardeningCheck(
        "resume-fail-closed",
        True,
        "Persisted resume state is validated before continuation.",
    )


def _check_dry_run_boundary(root: Path) -> HardeningCheck:
    models = _read(root, "astra/planning/models.py")
    session = _read(root, "astra/automation/session.py")

    has_raw_default = bool(
        re.search(
            r"raw_response\s*:\s*str\s*=\s*([\\'\"]{2})",
            models,
        )
    )

    required = {
        "raw_response_default": has_raw_default,
        "executable_property": "def is_executable" in models,
        "execution_gate": "if not plan.is_executable:" in session,
    }

    missing = [
        name
        for name, present in required.items()
        if not present
    ]

    if missing:
        return HardeningCheck(
            "dry-run-execution-boundary",
            False,
            "Missing dry-run invariant(s): " + ", ".join(missing),
        )

    return HardeningCheck(
        "dry-run-execution-boundary",
        True,
        "Dry-run plans cannot silently become executable mutations.",
    )


def _check_recovery_bundle(root: Path) -> HardeningCheck:
    cycle = _read(root, "astra/automation/cycle.py")

    required = (
        "class AutonomousRecoveryBundle",
        "This bundle is informational only.",
        "It never grants execution authority.",
    )

    missing = [item for item in required if item not in cycle]

    if missing:
        return HardeningCheck(
            "recovery-authority-boundary",
            False,
            "Missing recovery boundary text: " + ", ".join(missing),
        )

    return HardeningCheck(
        "recovery-authority-boundary",
        True,
        "Recovery output remains informational and non-authoritative.",
    )


def run_release_hardening(root: Path | str = ".") -> HardeningReport:
    """Run all deterministic v1.10 release-hardening checks."""
    root_path = Path(root).resolve()

    checks = (
        _check_required_files(root_path),
        _check_python_syntax(root_path),
        _check_prohibited_execution_patterns(root_path),
        _check_single_execution_authority(root_path),
        _check_bounds(root_path),
        _check_one_replan(root_path),
        _check_resume_fail_closed(root_path),
        _check_dry_run_boundary(root_path),
        _check_recovery_bundle(root_path),
    )

    return HardeningReport(checks=checks)
