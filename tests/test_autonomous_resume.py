from __future__ import annotations

from unittest.mock import MagicMock, patch

from astra.automation.controller import BoundedAutonomousController
from astra.automation.resume_state import AutonomousRunState
from astra.planning.models import (
    PlanRisk,
    PlannedStep,
    PlannerDecisionState,
    PlanningDecision,
    TaskGoal,
    TaskPlan,
)


def _ctx():
    ctx = MagicMock()
    ctx.storage.load_state.return_value = {}
    ctx.storage.save_state.return_value = None
    ctx.env.git.is_repo.return_value = True
    ctx.env.git.untracked_files.return_value = []
    return ctx


def _plan():
    goal = TaskGoal("resume task")
    steps = (
        PlannedStep(
            "s1", 1, "one", "obj", "rat",
            expected_verification="pytest",
            raw_response="diff-1",
        ),
        PlannedStep(
            "s2", 2, "two", "obj", "rat",
            expected_verification="pytest",
            raw_response="diff-2",
        ),
    )
    return TaskPlan(
        "plan-resume",
        goal,
        steps,
        (),
        risk=PlanRisk.LOW,
        max_steps=2,
        fingerprint_at_creation="fp0",
    )


def _obs():
    from astra.planning.models import RepositoryObservation
    return RepositoryObservation(
        is_repo=True,
        branch="v1.7.0-rc1",
        head_commit="HEAD",
        has_uncommitted_changes=False,
        untracked_files=(),
        project_profile={"test_candidates": ["pytest"]},
        workspace_fingerprint="fp1",
    )


def test_resume_state_roundtrip():
    state = AutonomousRunState(
        plan_id="p1",
        next_step_index=1,
        completed_step_ids=("s1",),
        selected_steps=("s1",),
        workspace_fingerprint="fp1",
        plan_fingerprint="fp0",
        status="running",
        updated_at="2026-08-31T00:00:00Z",
    )
    restored = AutonomousRunState.from_dict(state.to_dict())
    assert restored == state


def test_resume_rejects_malformed_state():
    ctx = _ctx()
    ctx.storage.load_state.return_value = {
        "autonomous_run": {"plan_id": "p1"}
    }
    controller = BoundedAutonomousController(ctx)

    with patch(
        "astra.automation.controller.observe_repository",
        return_value=_obs(),
    ):
        result = controller.run(_plan(), resume=True)

    assert result.status.value == "blocked"
    assert "No valid persisted" in result.reason


def test_resume_rejects_terminal_state():
    ctx = _ctx()
    ctx.storage.load_state.return_value = {
        "autonomous_run": AutonomousRunState(
            plan_id="plan-resume",
            next_step_index=1,
            completed_step_ids=("s1",),
            selected_steps=("s1",),
            workspace_fingerprint="fp1",
            plan_fingerprint="fp0",
            status="recovery_required",
        ).to_dict()
    }

    controller = BoundedAutonomousController(ctx)
    with patch(
        "astra.automation.controller.observe_repository",
        return_value=_obs(),
    ):
        result = controller.run(_plan(), resume=True)

    assert result.status.value == "blocked"
    assert "cannot be resumed" in result.reason


def test_resume_rejects_workspace_drift():
    ctx = _ctx()
    ctx.storage.load_state.return_value = {
        "autonomous_run": AutonomousRunState(
            plan_id="plan-resume",
            next_step_index=1,
            completed_step_ids=("s1",),
            selected_steps=("s1",),
            workspace_fingerprint="old",
            plan_fingerprint="fp0",
            status="running",
        ).to_dict()
    }

    controller = BoundedAutonomousController(ctx)
    with patch(
        "astra.automation.controller.observe_repository",
        return_value=_obs(),
    ):
        result = controller.run(_plan(), resume=True)

    assert result.status.value == "blocked"
    assert "Workspace changed" in result.reason


def test_resume_requires_explicit_flag():
    ctx = _ctx()
    plan = _plan()
    controller = BoundedAutonomousController(ctx)

    with patch(
        "astra.automation.controller.observe_repository",
        return_value=_obs(),
    ):
        result = controller.run(plan, resume=False)

    assert result.status.value == "blocked"
    assert "plan creation" in result.reason.lower()


def test_resume_persists_after_successful_step():
    ctx = _ctx()
    plan = _plan()

    ctx.storage.load_state.return_value = {
        "autonomous_run": AutonomousRunState(
            plan_id="plan-resume",
            next_step_index=1,
            completed_step_ids=("s1",),
            selected_steps=("s1",),
            workspace_fingerprint="fp1",
            plan_fingerprint="fp0",
            status="running",
        ).to_dict()
    }

    session_result = MagicMock()
    session_result.status.value = "completed"
    session_result.reason = "ok"
    session_result.step_results = (
        MagicMock(
            step_id="s2",
            succeeded=True,
            error=None,
        ),
    )

    controller = BoundedAutonomousController(ctx)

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
                selected_step=plan.steps[1],
            ),
            PlanningDecision(
                state=PlannerDecisionState.COMPLETED,
                reason="done",
            ),
        ],
    ), patch(
        "astra.automation.controller.BoundedTaskSessionEngine.run_session",
        return_value=session_result,
    ), patch.object(
        controller,
        "_save_state",
        return_value=True,
    ):
        result = controller.run(
            plan,
            yes=True,
            resume=True,
            plan_summary_fn=MagicMock(),
            apply_fn=MagicMock(),
            get_fingerprint_fn=lambda _ctx: "fp1",
        )

    assert result.succeeded is True
    assert result.completed_steps == 2


def test_resume_rejects_missing_workspace_fingerprint():
    """Regression test: _finish persists workspace_fingerprint="" and
    _resume_start guarded its drift comparison on that stored value being
    truthy, so an empty fingerprint skipped workspace verification altogether
    -- fail-open in a resume path contracted to fail closed. Resume must
    refuse when there is no workspace evidence to compare against."""
    ctx = _ctx()
    ctx.storage.load_state.return_value = {
        "autonomous_run": AutonomousRunState(
            plan_id="plan-resume",
            next_step_index=1,
            completed_step_ids=("s1",),
            selected_steps=("s1",),
            workspace_fingerprint="",
            plan_fingerprint="fp0",
            status="running",
        ).to_dict()
    }

    controller = BoundedAutonomousController(ctx)
    with patch(
        "astra.automation.controller.observe_repository",
        return_value=_obs(),
    ):
        state, error = controller._resume_start(_plan(), resume=True)

    assert state is None
    assert error is not None
    assert "fingerprint" in error.lower()
