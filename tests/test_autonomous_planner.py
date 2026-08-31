from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from astra.automation.decisions import TurnLifecycleState, TurnResult, TurnStatus
from astra.automation.session import BoundedTaskSessionEngine
from astra.automation.session_models import StepResult
from astra.memory.manager import EngineeringMemoryEngine
from astra.memory.models import MemoryCategory
from astra.planning.autonomous import (
    ABSOLUTE_MAX_PLAN_STEPS,
    DEFAULT_MAX_PLAN_STEPS,
    EvidenceGroundedPlanner,
    generate_plan_id,
)
from astra.planning.evidence import EvidenceCollector
from astra.planning.models import (
    EvidenceType,
    PlanRisk,
    PlannedStep,
    PlannerDecisionState,
    RepositoryObservation,
    StepStatus,
    TaskPlan,
)
from astra.planning.normalizer import normalize_task_goal
from astra.models.artifacts import DetectedArtifact, FileArtifact


def _ctx():
    ctx = MagicMock()
    ctx.storage.load_state.return_value = {"workspace_fingerprint": "fp0"}
    ctx.storage.load_memory_records.return_value = []
    ctx.env.git.is_repo.return_value = True
    ctx.env.git.has_uncommitted_changes.return_value = False
    ctx.env.git.untracked_files.return_value = []
    ctx.env.git.status_porcelain.return_value = ""
    ctx.env.git.current_branch.return_value = "v1.5.0-rc1"
    ctx.env.git.head_commit.return_value = "HEAD"
    return ctx


def _obs():
    return RepositoryObservation(
        is_repo=True,
        branch="v1.5.0-rc1",
        head_commit="HEAD",
        has_uncommitted_changes=False,
        untracked_files=(),
        porcelain_status="",
        project_profile={"language": "python", "test_candidates": ["pytest"]},
        workspace_fingerprint="fp0",
        relevant_files=(
            "astra/planning/models.py",
            "astra/automation/turn.py",
        ),
    )


def test_goal_normalization():
    goal = normalize_task_goal(
        "update astra/planning/models.py for planner support"
    )
    assert "astra/planning/models.py" in goal.requested_files
    assert "astra/planning" in goal.affected_areas


def test_plan_id_is_deterministic():
    assert generate_plan_id("goal", "fp0", 1) == generate_plan_id(
        "goal", "fp0", 1
    )


def test_dry_run_plan_is_not_executable():
    goal = normalize_task_goal("inspect planner")
    plan = EvidenceGroundedPlanner().create_plan(goal, _obs(), [])
    assert plan.steps
    assert plan.is_executable is False


def test_executable_payload_creates_executable_plan():
    goal = normalize_task_goal("apply planner change")
    plan = EvidenceGroundedPlanner().create_plan(
        goal,
        _obs(),
        [],
        executable_payloads=[{
            "step_id": "s1",
            "title": "Apply",
            "patch": "diff --git a/a.py b/a.py",
            "files": ["a.py"],
        }],
    )
    assert plan.is_executable is True
    assert plan.steps[0].raw_response.startswith("diff")


def test_untracked_files_block_plan():
    base = _obs()
    obs = RepositoryObservation(
        is_repo=True,
        branch=base.branch,
        head_commit=base.head_commit,
        has_uncommitted_changes=True,
        untracked_files=("scratch.py",),
        project_profile=base.project_profile,
        workspace_fingerprint="fp0",
    )
    goal = normalize_task_goal("change planner")
    plan = EvidenceGroundedPlanner().create_plan(goal, obs, [])
    assert plan.risk is PlanRisk.BLOCKED
    assert plan.metadata["block_reason"] == "untracked_files_present"


def test_missing_verification_blocks_plan():
    obs = RepositoryObservation(
        is_repo=True,
        branch="v1.5.0-rc1",
        head_commit="HEAD",
        has_uncommitted_changes=False,
        project_profile={"test_candidates": []},
        workspace_fingerprint="fp0",
    )
    goal = normalize_task_goal("change planner")
    plan = EvidenceGroundedPlanner().create_plan(goal, obs, [])
    assert plan.risk is PlanRisk.BLOCKED
    assert plan.metadata["block_reason"] == "no_verification_candidates"


def test_selection_blocks_missing_raw_response():
    goal = normalize_task_goal("inspect")
    step = PlannedStep(
        "s1", 1, "Dry", "obj", "rat",
        expected_verification="pytest",
        raw_response="",
    )
    plan = TaskPlan("p1", goal, (step,), (), fingerprint_at_creation="fp0")
    decision = EvidenceGroundedPlanner().select_next_step(plan, _obs(), [])
    assert decision.state is PlannerDecisionState.BLOCKED
    assert decision.block_reason == "missing_raw_response"


def test_dependency_selection():
    goal = normalize_task_goal("multi")
    s1 = PlannedStep(
        "s1", 1, "One", "obj", "rat",
        raw_response="diff", expected_verification="pytest",
    )
    s2 = PlannedStep(
        "s2", 2, "Two", "obj", "rat",
        raw_response="diff", expected_verification="pytest",
        dependencies=("s1",),
    )
    plan = TaskPlan("p1", goal, (s1, s2), (), fingerprint_at_creation="fp0")
    planner = EvidenceGroundedPlanner()

    first = planner.select_next_step(plan, _obs(), [])
    assert first.state is PlannerDecisionState.READY

    turn = TurnResult(
        status=TurnStatus.SUCCEEDED,
        lifecycle_state=TurnLifecycleState.SUCCEEDED,
    )
    second = planner.select_next_step(
        plan, _obs(), [StepResult("s1", 0, turn)]
    )
    assert second.state is PlannerDecisionState.READY
    assert second.selected_step == s2


def test_stale_plan_blocks():
    goal = normalize_task_goal("execute")
    step = PlannedStep(
        "s1", 1, "Step", "obj", "rat",
        raw_response="diff", expected_verification="pytest",
    )
    plan = TaskPlan("p1", goal, (step,), (), fingerprint_at_creation="fp0")
    stale = RepositoryObservation(
        is_repo=True,
        branch="v1.5.0-rc1",
        head_commit="HEAD",
        has_uncommitted_changes=False,
        workspace_fingerprint="different",
    )
    decision = EvidenceGroundedPlanner().select_next_step(plan, stale, [])
    assert decision.block_reason == "stale_workspace"


def test_single_replan_bound():
    goal = normalize_task_goal("fix")
    step = PlannedStep(
        "s1", 1, "Step", "obj", "rat",
        raw_response="diff", expected_verification="pytest",
    )
    plan = TaskPlan("p1", goal, (step,), (), fingerprint_at_creation="fp0")
    planner = EvidenceGroundedPlanner()

    replanned = planner.replan(
        goal, _obs(), plan, 0, "verification failed", []
    )
    assert replanned.is_replanned is True

    exhausted = planner.replan(
        goal, _obs(), replanned, 0, "failed again", []
    )
    assert exhausted.risk is PlanRisk.BLOCKED
    assert exhausted.metadata["block_reason"] == "replan_limit_exceeded"


def test_verified_memory_only():
    storage = MagicMock()
    storage.load_memory_records.return_value = []
    memory = EngineeringMemoryEngine(storage)

    record = memory.add_record(
        MemoryCategory.CONTRACT,
        "Verified contract",
        "Turn engine is mutation authority.",
        "turn.py",
        path="astra/automation/turn.py",
        version="v1.5.0-rc1",
        timestamp="2026-08-30T00:00:00Z",
    )
    memory.verify_record(record.record_id, verifier="test")

    memory.add_record(
        MemoryCategory.LESSON,
        "Unverified",
        "Should never surface.",
        "chat",
        version="v1.5.0-rc1",
        timestamp="2026-08-30T00:00:01Z",
    )

    goal = normalize_task_goal("turn planner")
    evidence = EvidenceCollector(memory).collect_evidence(goal, _obs())

    assert any(
        item.evidence_type is EvidenceType.VERIFIED_MEMORY
        for item in evidence
    )
    assert not any(
        "Should never surface" in item.statement
        for item in evidence
    )


def test_session_blocks_dry_run_plan():
    goal = normalize_task_goal("inspect")
    step = PlannedStep(
        "s1", 1, "Inspect", "obj", "rat",
        expected_verification="pytest",
        raw_response="",
    )
    plan = TaskPlan("p1", goal, (step,), (), fingerprint_at_creation="fp0")
    result = BoundedTaskSessionEngine(_ctx()).run_plan(plan)
    assert result.status.value == "blocked"


def test_hard_bounds():
    assert DEFAULT_MAX_PLAN_STEPS == 5
    assert ABSOLUTE_MAX_PLAN_STEPS == 10


def test_executable_payload_without_evidence_is_not_low_risk():
    """Regression test: the executable-payload branch assigned PlanRisk.LOW
    unconditionally, while the dry-run branch was evidence-gated -- so the path
    that mutates was labelled less risky than the path that cannot. Caller
    payloads with no evidence backing must not be labelled LOW."""
    goal = normalize_task_goal("apply caller supplied change")
    plan = EvidenceGroundedPlanner().create_plan(
        goal,
        _obs(),
        [],
        executable_payloads=[{"raw_response": "diff --git a/a.py b/a.py"}],
    )
    assert plan.is_executable is True
    assert plan.risk is PlanRisk.REVIEW
    assert plan.steps[0].risk is PlanRisk.REVIEW


def test_replan_limit_block_is_marked_replanned():
    """Regression test: _blocked() returned is_replanned=False, so the
    orchestrator's `replanned.is_replanned and replanned.is_blocked` branch
    never fired for replan_limit_exceeded and the case was misreported as a
    dry-run plan lacking executable payloads."""
    goal = normalize_task_goal("fix")
    step = PlannedStep(
        "s1", 1, "Step", "obj", "rat",
        raw_response="diff", expected_verification="pytest",
    )
    plan = TaskPlan("p1", goal, (step,), (), fingerprint_at_creation="fp0")
    planner = EvidenceGroundedPlanner()

    first = planner.replan(goal, _obs(), plan, 0, "failed", [])
    exhausted = planner.replan(goal, _obs(), first, 0, "again", [])

    assert exhausted.metadata["block_reason"] == "replan_limit_exceeded"
    assert exhausted.is_replanned is True
