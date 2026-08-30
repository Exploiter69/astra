"""Execution transaction primitives."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Only for type hints — a real top-level import here is circular, since
    # core.legacy imports create_checkpoint from this module.
    from ..core.legacy import AppContext

def create_checkpoint(ctx: "AppContext") -> bool:
    """Stash current tracked-file state under a labeled stash before a patch
    touches anything, so `rollback` has something specific to restore.

    Note: like `git diff`, `git stash` only covers tracked files by default —
    a patch can't touch a file it doesn't reference, so this is fine for
    rollback purposes, but it's not a snapshot of untracked files.
    """
    # Deferred import to avoid a circular import with core.legacy, which
    # imports create_checkpoint from this module. See untracked.py for the
    # same pattern.
    from ..core.legacy import UI, CHECKPOINT_LABEL

    with UI.spinner("Creating checkpoint before apply..."):
        result = ctx.env.git.stash_push(CHECKPOINT_LABEL)
    if 'No local changes to save' in result.stdout:
        UI.info("Working tree was already clean — no checkpoint needed before this apply.")
        return False
    if result.returncode != 0:
        UI.warn(f"Warning: could not create a checkpoint: {result.stderr.strip()}")
        return False
    UI.success(f"Checkpoint saved ('{CHECKPOINT_LABEL}') — run 'python astra.py rollback' to undo this apply.")
    return True
