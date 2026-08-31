
"""Behavioral tests for ASTRA v1.3 Engineering Memory."""

from __future__ import annotations

import json

from astra.core.legacy import Environment, StorageManager
from astra.memory.manager import EngineeringMemoryEngine
from astra.memory.models import (
    MemoryCategory,
    MemoryFilter,
    VerificationStatus,
)


def make_engine():
    return EngineeringMemoryEngine(StorageManager(Environment()))


def test_record_creation_is_unverified_and_persistent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    engine = make_engine()

    record = engine.add_record(
        MemoryCategory.CONTRACT,
        "Git checkpoint contract",
        "Checkpoint references must be exact.",
        "Repository GitAdapter contract.",
        path="astra/automation/recovery.py",
        version="v1.3.0-rc1",
        tags=("git", "contract"),
        timestamp="2026-01-01T00:00:00Z",
    )

    assert record.status is VerificationStatus.UNVERIFIED

    reloaded = make_engine()
    loaded = reloaded.get_record(record.record_id)

    assert loaded is not None
    assert loaded.statement == record.statement
    assert loaded.tags == ("contract", "git")


def test_verify_record_is_explicit(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    engine = make_engine()

    record = engine.add_record(
        MemoryCategory.LESSON,
        "Explicit verification",
        "Only explicit verification elevates authority.",
        "Tested repository behavior.",
        timestamp="2026-01-01T00:00:00Z",
    )

    assert record.is_verified is False

    verified = engine.verify_record(
        record.record_id,
        verifier="test",
        verification_evidence="Focused test passed.",
    )

    assert verified is not None
    assert verified.is_verified is True
    assert verified.metadata["verified_by"] == "test"


def test_verified_retrieval_excludes_unverified(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    engine = make_engine()

    engine.add_record(
        MemoryCategory.FAILURE,
        "Unverified failure",
        "Observed but not verified.",
        "Chat observation.",
        timestamp="2026-01-01T00:00:01Z",
    )

    verified = engine.add_record(
        MemoryCategory.INVARIANT,
        "Verified invariant",
        "Repository invariant.",
        "Repository evidence.",
        timestamp="2026-01-01T00:00:02Z",
    )
    engine.verify_record(verified.record_id, verifier="test")

    records = engine.retrieve_records()
    assert [r.record_id for r in records] == [verified.record_id]


def test_structured_filters_work(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    engine = make_engine()

    a = engine.add_record(
        MemoryCategory.SECURITY,
        "Security A",
        "A",
        "Evidence A",
        path="astra/security/command_policy.py",
        version="v1.3.0-rc1",
        tags=("security", "policy"),
        timestamp="2026-01-01T00:00:01Z",
    )
    b = engine.add_record(
        MemoryCategory.CONTRACT,
        "Contract B",
        "B",
        "Evidence B",
        path="astra/models/artifacts.py",
        version="v1.3.0-rc1",
        tags=("contract",),
        timestamp="2026-01-01T00:00:02Z",
    )

    engine.verify_record(a.record_id, verifier="test")
    engine.verify_record(b.record_id, verifier="test")

    sec = engine.retrieve_records(
        MemoryFilter(
            category=MemoryCategory.SECURITY,
            verified_only=True,
        )
    )
    assert [r.record_id for r in sec] == [a.record_id]

    path = engine.retrieve_records(
        MemoryFilter(
            path="astra/models",
            verified_only=True,
        )
    )
    assert [r.record_id for r in path] == [b.record_id]

    tag = engine.retrieve_records(
        MemoryFilter(
            tag="security",
            verified_only=True,
        )
    )
    assert [r.record_id for r in tag] == [a.record_id]


def test_failure_correction_lesson_chain_remains_unverified(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    engine = make_engine()

    failure, correction, lesson = engine.record_failure_lesson(
        "A guessed API failed.",
        "The actual repository contract was used.",
        "Never infer repository APIs.",
        "Repository source plus tests.",
        path="astra/automation/turn.py",
    )

    assert failure.category is MemoryCategory.FAILURE
    assert correction.category is MemoryCategory.CORRECTION
    assert lesson.category is MemoryCategory.LESSON
    assert not failure.is_verified
    assert not correction.is_verified
    assert not lesson.is_verified


def test_context_export_contains_only_verified_knowledge(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    engine = make_engine()

    verified = engine.add_record(
        MemoryCategory.SECURITY,
        "Execution authority",
        "Memory cannot authorize commands.",
        "Security-policy test.",
        timestamp="2026-01-01T00:00:00Z",
    )
    engine.verify_record(verified.record_id, verifier="test")

    engine.add_record(
        MemoryCategory.LESSON,
        "Unverified note",
        "This must not enter authoritative context.",
        "Unverified.",
        timestamp="2026-01-01T00:00:01Z",
    )

    exported = engine.export_context()

    assert "Execution authority" in exported
    assert "Unverified note" not in exported


def test_duplicate_record_id_is_deterministic(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    engine = make_engine()

    first = engine.add_record(
        MemoryCategory.INVARIANT,
        "Duplicate",
        "Same statement",
        "Evidence one",
        timestamp="2026-01-01T00:00:01Z",
    )

    second = engine.add_record(
        MemoryCategory.INVARIANT,
        "Duplicate",
        "Same statement",
        "Evidence two",
        timestamp="2026-01-01T00:00:02Z",
    )

    records = engine.list_records(
        MemoryFilter(verified_only=False)
    )

    assert first.record_id == second.record_id
    assert len(records) == 1
    assert records[0].evidence == "Evidence two"


def test_malformed_memory_record_is_ignored(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    storage = StorageManager(Environment())
    state = storage.load_state()
    state["engineering_memory"] = [
        {
            "category": "not-a-real-category",
            "status": "verified",
        }
    ]
    storage.STATE_PATH.write_text(
        json.dumps(state),
        encoding="utf-8",
    )

    engine = EngineeringMemoryEngine(storage)
    assert engine.list_records() == []


def test_memory_does_not_authorize_unsafe_execution(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from astra.security.command_policy import allowed_unattended

    engine = make_engine()
    record = engine.add_record(
        MemoryCategory.LESSON,
        "Unsafe command note",
        "An unsafe command may be described here.",
        "Evidence.",
    )

    engine.verify_record(record.record_id, verifier="test")

    assert allowed_unattended("bash evil.sh") is False


def test_turn_can_consume_verified_memory_context(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    from astra.automation.turn import AutonomousTurnEngine

    engine = make_engine()
    record = engine.add_record(
        MemoryCategory.CONTRACT,
        "Verified contract",
        "Repository contract is authoritative.",
        "Repository evidence.",
    )
    engine.verify_record(record.record_id, verifier="test")

    class Context:
        pass

    turn = AutonomousTurnEngine(
        Context(),
        memory_engine=engine,
    )

    context = turn.get_verified_context()

    assert "Verified contract" in context
    assert "Repository contract is authoritative." in context


def test_save_state_preserves_unrelated_state(tmp_path, monkeypatch):
    """Regression test: save_state rebuilt the state dict from scratch instead
    of loading it, so every call silently destroyed state it does not own —
    the engineering-memory store under MEMORY_KEY, and the workspace
    fingerprint that the autonomous stale-response guard reads
    (astra/automation/turn.py). cmd_apply calls save_state('apply',
    tests_passed=None) with no metadata, which was enough to erase both:
    memory records vanished, and with workspace_fingerprint gone the turn
    engine's saved_fp became None so the STALE_WORKSPACE check was skipped
    entirely. Only save_state did this; _record_35 and save_memory_records
    already loaded before writing."""
    monkeypatch.chdir(tmp_path)

    storage = StorageManager(Environment())
    storage.save_state('pack', None, workspace_fingerprint='FP1')

    record = EngineeringMemoryEngine(storage).add_record(
        MemoryCategory.CONTRACT,
        "Preserved contract",
        "Must survive an unrelated save_state call.",
        "Repository evidence.",
        timestamp="2026-01-01T00:00:00Z",
    )

    # Exactly what cmd_apply does: no metadata, so nothing re-supplies the
    # keys written above.
    storage.save_state('apply', None)

    state = storage.load_state()
    assert state['last_action'] == 'apply'
    assert state['tests_passed'] is None
    assert state['workspace_fingerprint'] == 'FP1'
    assert EngineeringMemoryEngine(storage).get_record(record.record_id) is not None
