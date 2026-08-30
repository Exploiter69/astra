from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from astra.automation.controller import BoundedAutonomousController
from astra.automation.decisions import TurnLifecycleState, TurnResult, TurnStatus
from astra.memory.manager import EngineeringMemoryEngine
from astra.memory.models import MemoryCategory
from astra.planning.autonomous import EvidenceGroundedPlanner
from astra.planning.models import (
    PlannerDecisionState,
    PlanRisk,
    PlannedStep,
    PlanningDecision,
    RepositoryObservation,
    TaskGoal,
    TaskPlan,
)


def _ctx():
    ctx = MagicMock()
    ctx.storage.load_state.return_value = {"workspace_fingerprint": "fp0"}
    ctx.storage.load_memory_records.return_value = []
    ctx.storage.save_state.return_value = None
    ctx.env.git.is_repo.return_value = True
    ctx.env.git.has_uncommitted_changes.return_value = False
    ctx.env.git.untracked_files.return_value = []
    ctx.env.git.status_porcelain.return_value = ""
    ctx.env.git.current_branch.return_value = "v1.6.0-rc1"
    ctx.env.git.head_commit.return_value = "HEAD"
    return ctx


def _obs():
    return RepositoryObservation(
        is_repo=True,
        branch="v1.6.0-rc1",
        head_commit="HEAD",
        has_uncommitted_changes=False,
        untracked_files=(),
        porcelain_status="",
        project_profile={"language": "python", "test_candidates": ["pytest"]},
        workspace_fingerprint="fp0",
        relevant_files=("astra/core/legacy.py",),
    )


def test_controller_rejects_dry_run_plan():
    goal = TaskGoal("inspect")
    step = PlannedStep(
        "s1", 1, "Inspect", "obj", "rat",
        expected_verification="pytest",
        raw_response="",
    )
    plan = TaskPlan(
        "plan1", goal, (step,), (),
        fingerprint_at_creation="fp0",
    )
    result = BoundedAutonomousController(_ctx()).run(plan)
    assert result.status.value == "blocked"
    assert result.state_recorded is True


def test_controller_selects_and_executes_one_step():
    goal = TaskGoal("change legacy")
    step = PlannedStep(
        "s1", 1, "Change legacy", "obj", "rat",
        expected_files=("astra/core/legacy.py",),
        expected_verification="pytest",
        raw_response="diff --git a/a.py b/a.py",
    )
    plan = TaskPlan(
        "plan1", goal, (step,), (),
        fingerprint_at_creation="fp0",
    )

    session_result = SimpleNamespace(
        status=SimpleNamespace(value="completed"),
        reason="ok",
        step_results=(
            SimpleNamespace(
                step_id="s1",
                succeeded=True,
                error=None,
            ),
        ),
    )

    controller = BoundedAutonomousController(_ctx())
    with patch(
        "astra.automation.controller.observe_repository",
        return_value=_obs(),
    ), patch.object(
        controller.planner,
        "select_next_step",
        side_effect=[
            PlanningDecision(
                state=PlannerDecisionState.READY,
                reason="ready",
                selected_step=step,
            ),
            PlanningDecision(
                state=PlannerDecisionState.COMPLETED,
                reason="done",
            ),
        ],
    ), patch(
        "astra.automation.controller.BoundedTaskSessionEngine.run_session",
        return_value=session_result,
    ) as run:
        result = controller.run(
            plan,
            yes=True,
            plan_summary_fn=MagicMock(),
            apply_fn=MagicMock(),
            get_fingerprint_fn=lambda _ctx: "fp0",
        )

    assert result.succeeded is True
    assert result.completed_steps == 1
    assert result.selected_steps == ("s1",)
    assert run.call_count == 1


def test_controller_blocks_stale_plan():
    goal = TaskGoal("stale")
    step = PlannedStep(
        "s1", 1, "Step", "obj", "rat",
        expected_verification="pytest",
        raw_response="diff",
    )
    plan = TaskPlan(
        "plan1", goal, (step,), (),
        fingerprint_at_creation="old",
    )

    stale_obs = _obs()
    stale_obs = RepositoryObservation(
        is_repo=True,
        branch=stale_obs.branch,
        head_commit=stale_obs.head_commit,
        has_uncommitted_changes=False,
        workspace_fingerprint="new",
    )

    with patch(
        "astra.automation.controller.observe_repository",
        return_value=stale_obs,
    ):
        result = BoundedAutonomousController(_ctx()).run(plan)

    assert result.status.value == "blocked"
    assert "changed since plan creation" in result.reason


def test_controller_preserves_max_step_bound():
    planner = EvidenceGroundedPlanner(max_steps=1)
    assert planner.max_steps == 1
