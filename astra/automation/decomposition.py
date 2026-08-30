
from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Mapping
from typing import Any, Optional

from .session_models import TaskSession, TaskStep

DEFAULT_MAX_STEPS = 5
ABSOLUTE_MAX_STEPS = 10


def _now_utc() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _session_id(raw_input: str, task_description: str, max_steps: int) -> str:
    canonical = json.dumps(
        {"task": task_description.strip(), "input": raw_input, "max_steps": max_steps},
        sort_keys=True,
        separators=(",", ":"),
    )
    return "session_" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _files(value: Any) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(str(x).strip() for x in value if str(x).strip())


def decompose_task_input(
    raw_input: str,
    task_description: str = "Engineering Task Session",
    max_steps: int = DEFAULT_MAX_STEPS,
    timestamp: Optional[str] = None,
) -> TaskSession:
    if not isinstance(raw_input, str):
        raise TypeError("raw_input must be a string")

    bounded = max(1, min(int(max_steps), ABSOLUTE_MAX_STEPS))
    trimmed = raw_input.strip()
    steps: list[TaskStep] = []

    if trimmed.startswith("{") and trimmed.endswith("}"):
        try:
            payload = json.loads(trimmed)
        except (TypeError, ValueError):
            payload = None

        if isinstance(payload, Mapping) and isinstance(payload.get("steps"), list):
            for idx, item in enumerate(payload["steps"]):
                if not isinstance(item, Mapping):
                    continue
                raw_response = item.get("raw_response", item.get("patch", item.get("response", "")))
                if not isinstance(raw_response, str) or not raw_response.strip():
                    continue
                step_id = str(item.get("step_id", f"step_{idx + 1}")).strip() or f"step_{idx + 1}"
                title = str(item.get("title", f"Step {idx + 1}")).strip() or f"Step {idx + 1}"
                metadata = item.get("metadata", {})
                steps.append(
                    TaskStep(
                        step_id=step_id,
                        step_index=idx,
                        title=title,
                        raw_response=raw_response,
                        declared_files=_files(item.get("files", [])),
                        expected_verification=str(item["verification"]).strip() if item.get("verification") else None,
                        metadata=dict(metadata) if isinstance(metadata, Mapping) else {},
                    )
                )

    if not steps and trimmed:
        steps.append(TaskStep(step_id="step_1", step_index=0, title="Direct Step 1", raw_response=raw_input))

    return TaskSession(
        session_id=_session_id(trimmed, task_description, bounded),
        task_description=task_description.strip() or "Engineering Task Session",
        max_steps=bounded,
        steps=tuple(steps),
        created_at=(timestamp or _now_utc()).strip(),
    )
