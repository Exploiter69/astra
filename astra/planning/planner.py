"""Planning layer for ASTRA.

This module owns action-plan construction.  It intentionally depends on
the modular artifact model and security/planning layers rather than
core.legacy.
"""

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from ..models.artifacts import DetectedArtifact
from .risk import risk_summary


def _workspace_fingerprint(context) -> str:
    """Hash Git status plus contents of changed/untracked files."""
    status = context.env.git.status_porcelain()
    h = hashlib.sha256(status.encode("utf-8", "replace"))

    paths = set()
    for line in status.splitlines():
        if len(line) < 4:
            continue
        path = line[3:]
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        paths.add(path)

    for path in sorted(paths):
        fp = Path(path)
        try:
            if fp.is_file():
                h.update(path.encode("utf-8", "replace"))
                h.update(fp.read_bytes())
        except OSError:
            h.update((path + "<unreadable>").encode())

    return h.hexdigest()


def _project_profile(context) -> dict:
    """Infer the current project language from standard project markers."""
    candidates = {
        "python": ["pyproject.toml", "pytest.ini", "setup.py", "requirements.txt"],
        "javascript": ["package.json"],
        "typescript": ["tsconfig.json", "package.json"],
        "go": ["go.mod"],
        "rust": ["Cargo.toml"],
        "java": ["pom.xml", "build.gradle", "build.gradle.kts"],
        "make": ["Makefile", "makefile"],
    }

    found = [
        language
        for language, names in candidates.items()
        if any(Path(name).exists() for name in names)
    ]

    if "typescript" in found and "javascript" in found:
        language = "typescript"
    elif found:
        language = found[0]
    else:
        language = "unknown"

    return {"language": language, "markers": found}


def _action_id(artifact: DetectedArtifact, fingerprint: str) -> str:
    payload = json.dumps(
        {
            "fingerprint": fingerprint,
            "kind": artifact.kind,
            "files": [asdict(x) for x in artifact.files],
            "commands": [asdict(x) for x in artifact.commands],
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def plan(context, artifact: DetectedArtifact) -> dict:
    fingerprint = _workspace_fingerprint(context)
    action_id = _action_id(artifact, fingerprint)
    risk = risk_summary(artifact)

    changes = []
    for file_artifact in artifact.files:
        path = Path(file_artifact.path)
        exists = path.exists()

        if file_artifact.operation == "delete":
            changes.append(
                {
                    "operation": "delete",
                    "path": file_artifact.path,
                    "exists": exists,
                }
            )
        elif exists:
            try:
                old = path.read_text(
                    encoding="utf-8",
                    errors="replace",
                )
                changes.append(
                    {
                        "operation": "modify",
                        "path": file_artifact.path,
                        "changed": old != file_artifact.content,
                        "exists": True,
                    }
                )
            except OSError:
                changes.append(
                    {
                        "operation": file_artifact.operation,
                        "path": file_artifact.path,
                        "changed": True,
                        "exists": True,
                    }
                )
        else:
            changes.append(
                {
                    "operation": "create",
                    "path": file_artifact.path,
                    "changed": True,
                    "exists": False,
                }
            )

    return {
        "action_id": action_id,
        "workspace_fingerprint": fingerprint,
        "risk": risk,
        "artifact_kind": artifact.kind,
        "confidence": artifact.confidence,
        "files": changes,
        "commands": [asdict(c) for c in artifact.commands],
        "project": _project_profile(context),
    }
