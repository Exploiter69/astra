
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from astra.automation.decomposition import decompose_task_input
from astra.automation.decisions import TurnLifecycleState, TurnResult, TurnStatus
from astra.automation.session import BoundedTaskSessionEngine
from astra.automation.session_models import SessionLifecycleState, SessionTerminalStatus, TaskSession, TaskStep
from astra.memory.manager import EngineeringMemoryEngine
from astra.memory.models import MemoryCategory


class FakeMemoryStorage:
    def __init__(self):
        self.records = []
    def load_memory_records(self):
        return list(self.records)
    def save_memory_records(self, records):
        self.records = list(records)
        return True


def test_decomposition_is_deterministic():
    manifest = json.dumps({"steps": [{"step_id": "s1", "title": "one", "raw_response": "raw-one", "files": ["a.py"]}, {"step_id": "s2", "title": "two", "raw_response": "raw-two", "files": ["b.py"]}]}, sort_keys=True)
    a = decompose_task_input(manifest, max_steps=5, timestamp='2026-08-30T00:00:00Z')
    b = decompose_task_input(manifest, max_steps=5, timestamp='2026-08-30T00:00:00Z')
    assert a.session_id == b.session_id
    assert a.steps == b.steps


def test_decomposition_keeps_extra_steps_visible_for_bound():
    manifest = json.dumps({"steps": [{"raw_response": f"raw-{i}"} for i in range(8)]})
    session = decompose_task_input(manifest, max_steps=3)
    assert len(session.steps) == 8
    assert session.max_steps == 3


def test_plain_input_becomes_single_exact_step():
    raw = '--- a/a.py\n+++ b/a.py\n'
    session = decompose_task_input(raw, timestamp='2026-08-30T00:00:00Z')
    assert len(session.steps) == 1
    assert session.steps[0].raw_response == raw


def test_verified_memory_retrieval_is_verified_only():
    storage = FakeMemoryStorage()
    memory = EngineeringMemoryEngine(storage)
    verified = memory.add_record(MemoryCategory.CONTRACT, 'Verified', 'Exact contract', 'repo evidence', timestamp='2026-08-30T00:00:01Z')
    memory.verify_record(verified.record_id, verifier='test')
    memory.add_record(MemoryCategory.LESSON, 'Unverified', 'Do not surface', 'chat', timestamp='2026-08-30T00:00:02Z')

    engine = BoundedTaskSessionEngine(MagicMock(), memory_engine=memory)
    context = engine.retrieve_verified_memory()
    assert 'Verified' in context
    assert 'Unverified' not in context


def _ctx():
    ctx = MagicMock()
    ctx.env.git.is_repo.return_value = True
    ctx.env.git.untracked_files.return_value = []
    ctx.storage.load_state.return_value = {'workspace_fingerprint': 'fp0'}
    return ctx


def _turn(status: TurnStatus) -> TurnResult:
    lifecycle = TurnLifecycleState.SUCCEEDED if status is TurnStatus.SUCCEEDED else TurnLifecycleState.BLOCKED
    return TurnResult(status=status, lifecycle_state=lifecycle, applied=status is TurnStatus.SUCCEEDED, mutation_attempted=status is TurnStatus.SUCCEEDED)


def test_session_reuses_v12_engine_and_stops_at_max():
    session = TaskSession(
        session_id='session-success', task_description='test', max_steps=2,
        steps=(TaskStep('s1', 0, 'one', 'raw1'), TaskStep('s2', 1, 'two', 'raw2'), TaskStep('s3', 2, 'three', 'raw3')),
        created_at='2026-08-30T00:00:00Z',
    )
    artifact = SimpleNamespace(kind='unified_diff', files=[])
    plan = {'risk': 'low', 'project': {'test_candidates': ['pytest']}}
    with patch('astra.automation.turn.AutonomousTurnEngine.execute_turn', side_effect=[
        TurnResult(
            status=TurnStatus.SUCCEEDED,
            lifecycle_state=TurnLifecycleState.SUCCEEDED,
            applied=True,
            mutation_attempted=True,
            workspace_fingerprint_before='fp0',
            workspace_fingerprint_after='fp1',
        ),
        TurnResult(
            status=TurnStatus.SUCCEEDED,
            lifecycle_state=TurnLifecycleState.SUCCEEDED,
            applied=True,
            mutation_attempted=True,
            workspace_fingerprint_before='fp1',
            workspace_fingerprint_after='fp2',
        ),
    ]) as execute:
        fps = iter(['fp0', 'fp0', 'fp1', 'fp1'])
        result = BoundedTaskSessionEngine(_ctx(), max_session_steps=2).run_session(
            session, yes=True,
            plan_summary_fn=lambda _ctx, _raw: (artifact, plan),
            apply_fn=MagicMock(),
            get_fingerprint_fn=lambda _ctx: next(fps),
        )
    assert result.status is SessionTerminalStatus.MAX_STEPS_EXCEEDED
    assert result.completed_steps == 2
    assert execute.call_count == 2


def test_session_blocks_undeclared_file():
    session = TaskSession(session_id='scope', task_description='scope', max_steps=1, steps=(TaskStep('s1', 0, 'one', 'raw', ('allowed.py',)),), created_at='2026-08-30T00:00:00Z')
    artifact = SimpleNamespace(kind='unified_diff', files=[SimpleNamespace(path='forbidden.py')])
    result = BoundedTaskSessionEngine(_ctx()).run_session(
        session, yes=True,
        plan_summary_fn=lambda _ctx, _raw: (artifact, {'risk': 'low', 'project': {'test_candidates': ['pytest']}}),
        apply_fn=MagicMock(),
        get_fingerprint_fn=lambda _ctx: 'fp0',
    )
    assert result.status is SessionTerminalStatus.BLOCKED
    assert 'undeclared file' in result.reason


def test_session_stops_on_recovery():
    session = TaskSession(session_id='recovery', task_description='failure', max_steps=2, steps=(TaskStep('s1', 0, 'one', 'raw1'), TaskStep('s2', 1, 'two', 'raw2')), created_at='2026-08-30T00:00:00Z')
    artifact = SimpleNamespace(kind='unified_diff', files=[])
    with patch('astra.automation.turn.AutonomousTurnEngine.execute_turn', return_value=_turn(TurnStatus.RECOVERY_REQUIRED)) as execute:
        result = BoundedTaskSessionEngine(_ctx()).run_session(
            session, yes=True,
            plan_summary_fn=lambda _ctx, _raw: (artifact, {'risk': 'low', 'project': {'test_candidates': ['pytest']}}),
            apply_fn=MagicMock(),
            get_fingerprint_fn=lambda _ctx: 'fp0',
        )
    assert result.status is SessionTerminalStatus.RECOVERY_REQUIRED
    assert result.failed_step_index == 0
    assert execute.call_count == 1


def test_session_propagates_user_stop():
    session = TaskSession(session_id='stop', task_description='stop', max_steps=1, steps=(TaskStep('s1', 0, 'one', 'raw'),), created_at='2026-08-30T00:00:00Z')
    with patch('astra.automation.turn.AutonomousTurnEngine.execute_turn', return_value=_turn(TurnStatus.STOPPED_BY_USER)):
        result = BoundedTaskSessionEngine(_ctx()).run_session(
            session, yes=False,
            plan_summary_fn=lambda _ctx, _raw: (SimpleNamespace(kind='unified_diff', files=[]), {'risk': 'low', 'project': {'test_candidates': ['pytest']}}),
            apply_fn=MagicMock(),
            get_fingerprint_fn=lambda _ctx: 'fp0',
            confirm_fn=lambda _prompt: 'n',
        )
    assert result.status is SessionTerminalStatus.STOPPED_BY_USER
