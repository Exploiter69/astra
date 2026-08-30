"""Deterministic v1.5 engineering-goal normalization."""

from __future__ import annotations

import re
from typing import Optional

from .models import TaskGoal


AREA_KEYWORD_MAP = {
    "memory": "astra/memory",
    "context": "astra/memory",
    "turn": "astra/automation/turn.py",
    "session": "astra/automation/session.py",
    "planner": "astra/planning",
    "planning": "astra/planning",
    "verification": "astra/automation/verification.py",
    "recovery": "astra/automation/recovery.py",
    "rollback": "astra/automation/recovery.py",
    "rules": "astra/automation/rules.py",
    "policy": "astra/security/command_policy.py",
    "security": "astra/security",
    "git": "astra/core/legacy.py",
}


def normalize_task_goal(
    raw_goal: str,
    explicit_files: Optional[list[str]] = None,
    explicit_verification: Optional[str] = None,
    constraints: Optional[list[str]] = None,
) -> TaskGoal:
    if not isinstance(raw_goal, str):
        raise TypeError("raw_goal must be a string")
    goal = raw_goal.strip()
    if not goal:
        raise ValueError("raw_goal must not be empty")

    words = set(re.findall(r"[A-Za-z0-9_]+", goal.lower()))
    areas = tuple(sorted({
        area for keyword, area in AREA_KEYWORD_MAP.items() if keyword in words
    }))

    files = []
    for item in explicit_files or []:
        value = str(item).strip().replace("\\", "/")
        if value and value not in files:
            files.append(value)

    for token in goal.split():
        value = token.strip("`'\"(),;:").replace("\\", "/")
        if value.startswith("http"):
            continue
        if value.endswith(".py") or value.startswith(("astra/", "tests/")):
            if value not in files:
                files.append(value)

    return TaskGoal(
        goal_text=goal,
        affected_areas=areas,
        explicit_constraints=tuple(str(x).strip() for x in (constraints or ()) if str(x).strip()),
        requested_files=tuple(files),
        requested_verification=(
            explicit_verification.strip()
            if explicit_verification and explicit_verification.strip()
            else None
        ),
        metadata={"token_count": len(words)},
    )
