from __future__ import annotations

from unittest.mock import MagicMock, patch

from astra.automation.cycle import (
    AutonomousCycleState,
    AutonomousRecoveryBundle,
    AutonomousCycleResult,
    BoundedAutonomousEngineeringCycle,
    parse_cycle_input,
)
from astra.automation.orchestrator import AutonomousOrchestrationResult


def _ctx():
    ctx = MagicMock()
    ctx.env.git.status_porcelain.return_value = "clean"
    ctx.env.git.is_repo.return_value = True
    return ctx


def _success():
    return AutonomousOrchestrationResult(
        goal="fix bug",
        initial_plan_id="plan1",
        initial_status="completed",
        initial_completed_steps=1,
        initial_total_steps=1,
        reason="ok",
    )


def _failure():
    return AutonomousOrchestrationResult(
        goal="fix bug",
        initial_plan_id="plan1",
        initial_status="recovery_required",
        initial_completed_steps=0,
        initial_total_steps=1,
        reason="verification failed",
    )


def test_parse_plain_goal():
    goal, steps, replans = parse_cycle_input("fix memory bug")
    assert goal == "fix memory bug"
    assert steps is None
    assert replans is None


def test_parse_manifest():
    goal, steps, replans = parse_cycle_input(
        '{"goal":"fix","steps":[{"raw_response":"diff"}],'
        '"replan_steps":[{"raw_response":"fixed"}]}'
    )
    assert goal == "fix"
    assert steps == [{"raw_response": "diff"}]
    assert replans == [{"raw_response": "fixed"}]


def test_empty_goal_blocks():
    cycle = BoundedAutonomousEngineeringCycle(_ctx())
    result = cycle.run("   ")
    assert result.state is AutonomousCycleState.BLOCKED
    assert result.succeeded is False


def test_successful_cycle():
    cycle = BoundedAutonomousEngineeringCycle(_ctx())

    with patch.object(
        cycle.orchestrator,
        "run_goal",
        return_value=_success(),
    ):
        result = cycle.run(
            "fix bug",
            executable_payloads=[{"raw_response": "diff"}],
        )

    assert result.state is AutonomousCycleState.COMPLETED
    assert result.succeeded is True
    assert result.replanned is False


def test_failed_cycle_generates_recovery_bundle():
    cycle = BoundedAutonomousEngineeringCycle(_ctx())

    with patch.object(
        cycle.orchestrator,
        "run_goal",
        return_value=_failure(),
    ):
        result = cycle.run(
            "fix bug",
            executable_payloads=[{"raw_response": "diff"}],
        )

    assert result.state is AutonomousCycleState.RECOVERING
    assert result.succeeded is False
    assert result.recovery_bundle is not None
    assert "verification failed" in result.recovery_bundle.render()


def test_replan_success_is_completed():
    cycle = BoundedAutonomousEngineeringCycle(_ctx())

    replanned = AutonomousOrchestrationResult(
        goal="fix bug",
        initial_plan_id="plan1",
        initial_status="recovery_required",
        initial_completed_steps=0,
        initial_total_steps=1,
        replanned=True,
        replan_id="plan2",
        replan_status="completed",
        replan_completed_steps=1,
        replan_total_steps=1,
        reason="fixed",
    )

    with patch.object(
        cycle.orchestrator,
        "run_goal",
        return_value=replanned,
    ):
        result = cycle.run(
            "fix bug",
            executable_payloads=[{"raw_response": "diff"}],
            replan_payloads=[{"raw_response": "fixed-diff"}],
        )

    assert result.state is AutonomousCycleState.COMPLETED
    assert result.succeeded is True
    assert result.replanned is True


def test_replan_failure_is_recovery_state():
    cycle = BoundedAutonomousEngineeringCycle(_ctx())

    replanned_failure = AutonomousOrchestrationResult(
        goal="fix bug",
        initial_plan_id="plan1",
        initial_status="recovery_required",
        initial_completed_steps=0,
        initial_total_steps=1,
        replanned=True,
        replan_id="plan2",
        replan_status="recovery_required",
        replan_completed_steps=0,
        replan_total_steps=1,
        reason="corrected verification failed",
    )

    with patch.object(
        cycle.orchestrator,
        "run_goal",
        return_value=replanned_failure,
    ):
        result = cycle.run(
            "fix bug",
            executable_payloads=[{"raw_response": "diff"}],
            replan_payloads=[{"raw_response": "fixed-diff"}],
        )

    assert result.state is AutonomousCycleState.RECOVERING
    assert result.replanned is True


def test_recovery_bundle_render_is_deterministic():
    bundle = AutonomousRecoveryBundle(
        goal="x",
        initial_plan_id="p1",
        initial_status="failed",
        replan_id="p2",
        replan_status="blocked",
        reason="bad verification",
        git_status=" M file.py",
    )
    rendered = bundle.render()
    assert "ASTRA AUTONOMOUS RECOVERY BUNDLE" in rendered
    assert "bad verification" in rendered
    assert " M file.py" in rendered


def test_result_property():
    result = AutonomousCycleResult(
        goal="x",
        state=AutonomousCycleState.COMPLETED,
        orchestration=_success(),
    )
    assert result.succeeded is True
    assert result.replanned is False


def test_fixed_max_step_bound():
    cycle = BoundedAutonomousEngineeringCycle(_ctx(), max_steps=100)
    assert cycle.max_steps == 10
