"""Deterministic local repository observation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .models import RepositoryObservation


def observe_repository(ctx: Any, root_path: Path = Path(".")) -> RepositoryObservation:
    git = getattr(getattr(ctx, "env", None), "git", None)
    is_repo = bool(git and git.is_repo())

    branch = "unknown"
    head = "unknown"
    dirty = False
    status = ""
    untracked = []

    if is_repo:
        dirty = bool(git.has_uncommitted_changes())
        status = git.status_porcelain() or ""
        untracked = sorted(
            str(p).replace("\\", "/")
            for p in (git.untracked_files() or ())
        )

        branch_fn = getattr(git, "current_branch", None)
        head_fn = getattr(git, "head_commit", None)
        if callable(branch_fn):
            branch = str(branch_fn() or "unknown")
        if callable(head_fn):
            head = str(head_fn() or "unknown")

    relevant = []
    for directory in ("astra", "tests"):
        root = root_path / directory
        if root.exists():
            relevant.extend(
                p.as_posix()
                for p in sorted(root.rglob("*.py"))
                if "__pycache__" not in p.parts
            )

    from .planner import _project_profile, _workspace_fingerprint
    profile = dict(_project_profile(ctx))
    try:
        legacy_profile = getattr(__import__("astra.core.legacy", fromlist=["_project_profile_final_35"]), "_project_profile_final_35")
        profile = dict(legacy_profile(ctx))
    except (AttributeError, ImportError):
        pass

    return RepositoryObservation(
        is_repo=is_repo,
        branch=branch,
        head_commit=head,
        has_uncommitted_changes=dirty,
        untracked_files=tuple(untracked),
        porcelain_status=status,
        project_profile=profile,
        workspace_fingerprint=_workspace_fingerprint(ctx),
        relevant_files=tuple(relevant),
    )
