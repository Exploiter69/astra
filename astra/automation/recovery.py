from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional


@dataclass(frozen=True)
class RollbackResult:
    """Outcome of restoring a pre-apply transaction boundary."""

    attempted: bool
    succeeded: bool
    message: str


def execute_checkpoint_rollback(
    ctx: Any,
    mutation_attempted: bool = False,
    checkpoint_created: bool = False,
    checkpoint_ref: Optional[str] = None,
) -> RollbackResult:
    """Restore pre-apply state without ever guessing a stash reference.

    A missing exact checkpoint ref is fail-closed: reset is refused because
    reset would otherwise destroy changes that were protected by the unknown
    checkpoint.
    """
    if not mutation_attempted:
        return RollbackResult(
            attempted=False,
            succeeded=True,
            message="No mutation was attempted; working tree left untouched.",
        )

    git_env = getattr(getattr(ctx, "env", None), "git", None)
    if git_env is None or not git_env.is_repo():
        return RollbackResult(
            attempted=False,
            succeeded=False,
            message="Git repository environment unavailable for rollback.",
        )

    if checkpoint_created and not checkpoint_ref:
        return RollbackResult(
            attempted=True,
            succeeded=False,
            message=(
                "Checkpoint was created but checkpoint_ref is missing; "
                "refusing reset to protect pre-existing changes."
            ),
        )

    try:
        reset_res = git_env.reset_hard_head()
        if hasattr(reset_res, "returncode") and reset_res.returncode != 0:
            return RollbackResult(
                attempted=True,
                succeeded=False,
                message=(
                    "git.reset_hard_head() failed: "
                    f"{getattr(reset_res, 'stderr', '').strip()}"
                ),
            )

        if not checkpoint_created:
            return RollbackResult(
                attempted=True,
                succeeded=True,
                message="Clean pre-apply state restored via reset_hard_head.",
            )

        pop_res = git_env.stash_pop(checkpoint_ref)
        if hasattr(pop_res, "returncode") and pop_res.returncode != 0:
            return RollbackResult(
                attempted=True,
                succeeded=False,
                message=(
                    f"git.stash_pop({checkpoint_ref}) failed: "
                    f"{getattr(pop_res, 'stderr', '').strip()}"
                ),
            )

        return RollbackResult(
            attempted=True,
            succeeded=True,
            message=f"Pre-apply checkpoint ({checkpoint_ref}) restored successfully.",
        )
    except Exception as exc:
        return RollbackResult(
            attempted=True,
            succeeded=False,
            message=f"Rollback encountered exception: {exc}",
        )


def capture_git_status(ctx: Any) -> str:
    try:
        git_env = getattr(getattr(ctx, "env", None), "git", None)
        if git_env is None or not git_env.is_repo():
            return "git status unavailable"
        return git_env.status_porcelain()
    except Exception:
        return "git status unavailable"


def build_recovery_prompt(failure: str, git_status: str) -> str:
    status_text = git_status.strip() or "clean"
    return (
        "ASTRA RECOVERY REQUEST\n\n"
        "The previous model-generated change was applied, but verification failed.\n"
        "Work against the CURRENT workspace, not an older response.\n\n"
        f"Failure:\n{failure.strip()}\n\n"
        f"Current Git status:\n{status_text}\n\n"
        "Return the smallest correction required for the CURRENT workspace. "
        "Use any Astra-supported artifact format. Do not assume the previous patch still applies."
    )
