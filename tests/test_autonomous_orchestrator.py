from __future__ import annotations

from unittest.mock import MagicMock, patch

from astra.automation.orchestrator import (
    BoundedAutonomousOrchestrator,
    AutonomousOrchestrationResult,
)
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
    ctx.storage.load_memory_records.return_value = []
    ctx.storage.load_state.return_value = {"workspace_fingerprint": "fp0"}
    ctx.storage.save_state.return_value = None
    ctx.env.git.is_repo.return_value = True
    ctx.env.git.has_uncommitted_changes.return_value = False
    ctx.env.git.untracked_files.return_value = []
    ctx.env.git.status_porcelain.return_value = ""
    ctx.env.git.current_branch.return_value = "v1.8.0-rc1"
    ctx.env.git.head_commit.return_value = "HEAD"
    return ctx


def _plan():
    goal = TaskGoal("orchestrate task")
    step = PlannedStep(
        "s1",
        1,
        "Step 1",
        "objective",
        "rationale",
        expected_verification="pytest",
        raw_response="diff",
    )
    return TaskPlan(
        "plan1",
        goal,
        (step,),
        (),
        risk=PlanRisk.LOW,
        max_steps=5,
        fingerprint_at_creation="fp0",
    )


def test_result_success():
    result = AutonomousOrchestrationResult(
        goal="x",
        initial_plan_id="p1",
        initial_status="completed",
        initial_completed_steps=1,
        initial_total_steps=1,
    )
    assert result.succeeded is True


def test_result_replan_success():
    result = AutonomousOrchestrationResult(
        goal="x",
        initial_plan_id="p1",
        initial_status="recovery_required",
        initial_completed_steps=0,
        initial_total_steps=1,
        replanned=True,
        replan_id="p2",
        replan_status="completed",
        replan_completed_steps=1,
        replan_total_steps=1,
    )
    assert result.succeeded is True


def test_empty_goal_blocks():
    result = BoundedAutonomousOrchestrator(_ctx()).run_goal("   ")
    assert result.succeeded is False
    assert result.initial_status == "blocked"


def test_initial_success_does_not_replan():
    ctx = _ctx()
    controller_result = MagicMock()
    controller_result.succeeded = True
    controller_result.status.value = "completed"
    controller_result.completed_steps = 1
    controller_result.total_steps = 1
    controller_result.reason = "ok"

    with patch(
        "astra.automation.controller.BoundedAutonomousController.run",
        return_value=controller_result,
    ), patch(
        "astra.automation.orchestrator.observe_repository",
        create=True,
    ):
        # Use an injected lightweight component path by patching internals.
        orch = BoundedAutonomousOrchestrator(ctx)
        with patch.object(
            orch,
            "_components",
        ) as components:
            memory = MagicMock()
            planner = MagicMock()
            collector_cls = MagicMock()
            normalizer = MagicMock(return_value=TaskGoal("x"))
            observer = MagicMock(
                return_value=MagicMock(
                    untracked_files=(),
                    workspace_fingerprint="fp0",
                    project_profile={"test_candidates": ["pytest"]},
                )
            )
            controller_cls = MagicMock()
            memory_filter = MagicMock()

            collector = MagicMock()
            collector.collect_evidence.return_value = []
            collector_cls.return_value = collector

            planner.create_plan.return_value = _plan()
            controller_instance = MagicMock()
            controller_instance.run.return_value = controller_result
            controller_cls.return_value = controller_instance

            components.return_value = (
                memory,
                planner,
                collector_cls,
                normalizer,
                observer,
                controller_cls,
                memory_filter,
            )

            result = orch.run_goal(
                "x",
                executable_payloads=[{"raw_response": "diff"}],
                yes=True,
            )

    assert result.succeeded is True
    assert result.replanned is False
    assert result.initial_status == "completed"
    assert planner.replan.called is False


def test_missing_replan_payloads_stops_after_first_failure():
    orch = BoundedAutonomousOrchestrator(_ctx())

    memory = MagicMock()
    planner = MagicMock()
    collector_cls = MagicMock()
    normalizer = MagicMock(return_value=TaskGoal("x"))
    observer = MagicMock(
        return_value=MagicMock(
            untracked_files=(),
            workspace_fingerprint="fp0",
            project_profile={"test_candidates": ["pytest"]},
        )
    )
    controller_cls = MagicMock()

    collector = MagicMock()
    collector.collect_evidence.return_value = []
    collector_cls.return_value = collector

    planner.create_plan.return_value = _plan()

    failed = MagicMock()
    failed.succeeded = False
    failed.status.value = "recovery_required"
    failed.completed_steps = 0
    failed.total_steps = 1
    failed.reason = "verification failed"

    controller = MagicMock()
    controller.run.return_value = failed
    controller_cls.return_value = controller

    with patch.object(
        orch,
        "_components",
        return_value=(
            memory,
            planner,
            collector_cls,
            normalizer,
            observer,
            controller_cls,
            MagicMock(),
        ),
    ):
        result = orch.run_goal("x", executable_payloads=[{"raw_response": "diff"}])

    assert result.replanned is False
    assert result.initial_status == "recovery_required"
    assert "no replan payloads" in result.reason.lower()
    planner.replan.assert_not_called()


def test_replan_is_executed_once_when_payloads_exist():
    orch = BoundedAutonomousOrchestrator(_ctx())

    memory = MagicMock()
    planner = MagicMock()
    collector_cls = MagicMock()
    normalizer = MagicMock(return_value=TaskGoal("x"))

    observation = MagicMock(
        untracked_files=(),
        workspace_fingerprint="fp0",
        project_profile={"test_candidates": ["pytest"]},
    )
    observer = MagicMock(return_value=observation)

    collector = MagicMock()
    collector.collect_evidence.return_value = []

    initial = _plan()

    replanned = TaskPlan(
        "plan2",
        initial.goal,
        initial.steps,
        initial.evidence_collected,
        risk=PlanRisk.LOW,
        max_steps=5,
        fingerprint_at_creation="fp0",
        is_replanned=True,
    )

    planner.create_plan.return_value = initial
    planner.replan.return_value = replanned

    failed = MagicMock()
    failed.succeeded = False
    failed.status.value = "recovery_required"
    failed.completed_steps = 0
    failed.total_steps = 1
    failed.reason = "verification failed"

    success = MagicMock()
    success.succeeded = True
    success.status.value = "completed"
    success.completed_steps = 1
    success.total_steps = 1
    success.reason = "replan succeeded"

    controller_instance = MagicMock()
    controller_instance.run.side_effect = [failed, success]

    controller_cls = MagicMock(return_value=controller_instance)

    collector_cls.return_value = collector

    with patch.object(
        orch,
        "_components",
        return_value=(
            memory,
            planner,
            collector_cls,
            normalizer,
            observer,
            controller_cls,
            MagicMock(),
        ),
    ):
        result = orch.run_goal(
            "x",
            executable_payloads=[{"raw_response": "diff"}],
            replan_payloads=[{"raw_response": "corrected-diff"}],
            yes=True,
        )

    assert result.replanned is True
    assert result.initial_status == "recovery_required"
    assert result.replan_status == "completed"
    assert controller_instance.run.call_count == 2
    planner.replan.assert_called_once()


def test_orchestrator_respects_fixed_bound():
    orch = BoundedAutonomousOrchestrator(_ctx(), max_steps=50)
    assert orch.max_steps == 10
