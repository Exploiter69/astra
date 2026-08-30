"""
Baseline test suite for the ASTRA smart dispatcher auto-rule pipeline.

These tests exercise the public orchestration boundary `cmd_auto` and the
public registry `AUTO_RULES` exported by `astra.core.legacy`.

This test suite is designed to pass 100% unchanged both BEFORE extraction
(against the inline legacy implementation) and AFTER extraction (against
`astra.automation.rules` wired through `astra.core.legacy`).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

from astra.core.legacy import AUTO_RULES, AutoState, cmd_auto


# =============================================================================
# FIXTURES
# =============================================================================

@pytest.fixture
def mock_ctx():
    """Constructs a structural mock adhering to RuleContext & AppContext."""
    ctx = MagicMock()
    ctx.storage.load_state.return_value = None
    ctx.read_clipboard.return_value = ""
    ctx.env.tests.run.return_value = (True, "all tests passed")
    ctx.env.git.has_uncommitted_changes.return_value = False
    ctx.env.git.untracked_files.return_value = []
    return ctx


# =============================================================================
# 1. REGISTRY & METAPROGRAMMING INVARIANTS
# =============================================================================

def test_auto_rules_registry_count_and_order():
    """Verifies AUTO_RULES contains exactly 4 rules in exact registration sequence."""
    assert len(AUTO_RULES) == 4
    rule_names = [rule.__name__ for rule in AUTO_RULES]
    assert rule_names == [
        "rule_pending_patch",
        "rule_failing_tests",
        "rule_uncommitted_changes",
        "rule_nothing_to_do",
    ]


def test_auto_rules_isolated_subprocess_reload():
    """Verifies that an isolated process imports exactly 4 rules and maintains them across reload."""
    script = (
        "import importlib, sys;"
        "import astra.core.legacy as legacy;"
        "expected = ["
        "'rule_pending_patch', 'rule_failing_tests', "
        "'rule_uncommitted_changes', 'rule_nothing_to_do'"
        "];"
        "initial_names = [r.__name__ for r in legacy.AUTO_RULES];"
        "assert len(legacy.AUTO_RULES) == 4, f'Initial count expected 4, got {len(legacy.AUTO_RULES)}';"
        "assert initial_names == expected, f'Initial order unexpected: {initial_names}';"
        "importlib.reload(legacy);"
        "reloaded_names = [r.__name__ for r in legacy.AUTO_RULES];"
        "assert len(legacy.AUTO_RULES) == 4, f'Reloaded count expected 4, got {len(legacy.AUTO_RULES)}';"
        "assert reloaded_names == expected, f'Reloaded order unexpected: {reloaded_names}';"
        "print('RELOAD_OK')"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"Subprocess failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    assert "RELOAD_OK" in result.stdout


# =============================================================================
# 2. RULE 1: PENDING PATCH ON CLIPBOARD
# =============================================================================

@patch("astra.core.legacy.cmd_apply")
@patch("astra.core.legacy.looks_like_diff")
@patch("astra.core.legacy.UI")
def test_cmd_auto_pending_patch_accept(mock_ui, mock_looks_like_diff, mock_cmd_apply, mock_ctx):
    """Pending patch detected on clipboard + user confirms 'y' -> runs cmd_apply and halts."""
    mock_ctx.read_clipboard.return_value = "--- a/file\n+++ b/file\n@@ -1 +1 @@\n-old\n+new\n"
    mock_looks_like_diff.return_value = True
    mock_ui.ask.return_value = "y"

    cmd_auto(mock_ctx, [])

    mock_ui.info.assert_any_call("Detected what looks like a patch on your clipboard.")
    mock_ui.ask.assert_called_once_with("Apply it now? (y/n): ")
    mock_cmd_apply.assert_called_once_with(mock_ctx, [])
    # Pipeline short-circuited: subsequent rules must NOT run
    mock_ctx.env.tests.run.assert_not_called()
    mock_ctx.env.git.has_uncommitted_changes.assert_not_called()


@patch("astra.core.legacy.cmd_apply")
@patch("astra.core.legacy.looks_like_diff")
@patch("astra.core.legacy.UI")
def test_cmd_auto_pending_patch_decline(mock_ui, mock_looks_like_diff, mock_cmd_apply, mock_ctx):
    """Pending patch detected on clipboard + user declines 'n' -> logs skip and falls through."""
    mock_ctx.read_clipboard.return_value = "--- a/file\n+++ b/file\n@@ -1 +1 @@\n-old\n+new\n"
    mock_looks_like_diff.return_value = True
    mock_ui.ask.return_value = "n"

    cmd_auto(mock_ctx, [])

    mock_ui.info.assert_any_call("Detected what looks like a patch on your clipboard.")
    mock_ui.info.assert_any_call("Skipping. Note: continuing past this will overwrite that clipboard content.")
    mock_cmd_apply.assert_not_called()
    # Fell through to evaluate live tests and subsequent rules
    mock_ctx.env.tests.run.assert_called_once()


@patch("astra.core.legacy.cmd_apply")
@patch("astra.core.legacy.looks_like_diff")
@patch("astra.core.legacy.UI")
def test_cmd_auto_pending_patch_non_diff_fallthrough(mock_ui, mock_looks_like_diff, mock_cmd_apply, mock_ctx):
    """Non-diff content on clipboard -> does not prompt, falls through."""
    mock_ctx.read_clipboard.return_value = "just some regular text"
    mock_looks_like_diff.return_value = False

    cmd_auto(mock_ctx, [])

    mock_ui.ask.assert_not_called()
    mock_cmd_apply.assert_not_called()
    mock_ctx.env.tests.run.assert_called_once()


# =============================================================================
# 3. RULE 2: FAILING TESTS
# =============================================================================

@patch("astra.core.legacy.cmd_sync")
@patch("astra.core.legacy.UI")
def test_cmd_auto_failing_tests_invokes_sync(mock_ui, mock_cmd_sync, mock_ctx):
    """Failing test run -> tips user, calls cmd_sync with precomputed tuple, and halts."""
    mock_ctx.env.tests.run.return_value = (False, "FAILED tests/test_core.py - AssertionError")

    cmd_auto(mock_ctx, [])

    mock_ctx.env.tests.run.assert_called_once()
    mock_ui.tip.assert_called_once_with("Tests are failing — packaging the failure report now.")
    mock_cmd_sync.assert_called_once_with(
        mock_ctx,
        [],
        precomputed=(False, "FAILED tests/test_core.py - AssertionError"),
    )
    # Pipeline claimed: git status checks must NOT run
    mock_ctx.env.git.has_uncommitted_changes.assert_not_called()


@patch("astra.core.legacy.cmd_sync")
@patch("astra.core.legacy.UI")
def test_cmd_auto_passing_tests_fallthrough(mock_ui, mock_cmd_sync, mock_ctx):
    """Passing test run -> does not invoke sync, falls through to git checks."""
    mock_ctx.env.tests.run.return_value = (True, "50 passed in 2.0s")

    cmd_auto(mock_ctx, [])

    mock_ctx.env.tests.run.assert_called_once()
    mock_cmd_sync.assert_not_called()
    mock_ctx.env.git.has_uncommitted_changes.assert_called_once()


# =============================================================================
# 4. RULE 3: DIRTY WORKING TREE
# =============================================================================

@patch("astra.core.legacy.cmd_diff")
@patch("astra.core.legacy.UI")
def test_cmd_auto_dirty_tree_uncommitted_changes_accept(mock_ui, mock_cmd_diff, mock_ctx):
    """Tracked uncommitted changes + user confirms 'y' -> calls cmd_diff and halts."""
    mock_ctx.env.git.has_uncommitted_changes.return_value = True
    mock_ctx.env.git.untracked_files.return_value = []
    mock_ui.ask.return_value = "y"

    cmd_auto(mock_ctx, [])

    mock_ui.success.assert_any_call("Tests are passing, and you have uncommitted changes.")
    mock_ui.ask.assert_called_once_with("Copy a diff for review now? (y/n): ")
    mock_cmd_diff.assert_called_once_with(mock_ctx, [])


@patch("astra.core.legacy.cmd_diff")
@patch("astra.core.legacy.UI")
def test_cmd_auto_dirty_tree_untracked_files_accept(mock_ui, mock_cmd_diff, mock_ctx):
    """Untracked files alone make the tree dirty and trigger the diff path."""
    mock_ctx.env.git.has_uncommitted_changes.return_value = False
    mock_ctx.env.git.untracked_files.return_value = [Path("new_file.py")]
    mock_ui.ask.return_value = "y"

    cmd_auto(mock_ctx, [])

    mock_ui.success.assert_any_call(
        "Tests are passing, and you have uncommitted changes."
    )
    mock_ui.ask.assert_called_once_with("Copy a diff for review now? (y/n): ")
    mock_cmd_diff.assert_called_once_with(mock_ctx, [])

@patch("astra.core.legacy.cmd_diff")
@patch("astra.core.legacy.UI")
def test_cmd_auto_dirty_tree_uncommitted_changes_decline(mock_ui, mock_cmd_diff, mock_ctx):
    """Tracked uncommitted changes + user declines 'n' -> logs info and claims turn without diff."""
    mock_ctx.env.git.has_uncommitted_changes.return_value = True
    mock_ctx.env.git.untracked_files.return_value = []
    mock_ui.ask.return_value = "n"

    cmd_auto(mock_ctx, [])

    mock_ui.success.assert_any_call("Tests are passing, and you have uncommitted changes.")
    mock_cmd_diff.assert_not_called()
    mock_ui.info.assert_any_call("Okay — run 'python astra.py diff' or 'sync' whenever you're ready.")
    # Rule 3 claimed turn: Rule 4 ("Nothing to do") must NOT be logged
    assert not any("Nothing to do" in str(c) for c in mock_ui.success.mock_calls)



@patch("astra.core.legacy.cmd_diff")
@patch("astra.core.legacy.UI")
def test_cmd_auto_clean_tree_fallthrough(mock_ui, mock_cmd_diff, mock_ctx):
    """Clean tree (no uncommitted, no untracked) -> falls through to Rule 4."""
    mock_ctx.env.git.has_uncommitted_changes.return_value = False
    mock_ctx.env.git.untracked_files.return_value = []

    cmd_auto(mock_ctx, [])

    mock_cmd_diff.assert_not_called()
    mock_ui.success.assert_called_once_with(
        "Tests are passing and the working tree is clean. Nothing to do."
    )


# =============================================================================
# 5. RULE 4: CLEAN TREE & BACKSTOP
# =============================================================================

@patch("astra.core.legacy.UI")
def test_cmd_auto_nothing_to_do_backstop(mock_ui, mock_ctx):
    """Clean tree backstop always logs success message and halts cleanly."""
    cmd_auto(mock_ctx, [])

    mock_ui.success.assert_called_once_with(
        "Tests are passing and the working tree is clean. Nothing to do."
    )


# =============================================================================
# 6. PIPELINE SHORT-CIRCUITING (FIRST-TRUE-WINS)
# =============================================================================

@patch("astra.core.legacy.cmd_apply")
@patch("astra.core.legacy.looks_like_diff")
@patch("astra.core.legacy.UI")
def test_cmd_auto_first_true_wins_short_circuit(mock_ui, mock_looks_like_diff, mock_cmd_apply, mock_ctx):
    """When an earlier rule claims the turn, subsequent rules never execute."""
    mock_ctx.read_clipboard.return_value = "--- a/file\n+++ b/file\n@@ -1 +1 @@\n-a\n+b\n"
    mock_looks_like_diff.return_value = True
    mock_ui.ask.return_value = "y"
    mock_ctx.env.tests.run.return_value = (False, "Should not be executed")
    mock_ctx.env.git.has_uncommitted_changes.return_value = True

    cmd_auto(mock_ctx, [])

    mock_cmd_apply.assert_called_once_with(mock_ctx, [])
    mock_ctx.env.tests.run.assert_not_called()
    mock_ctx.env.git.has_uncommitted_changes.assert_not_called()


# =============================================================================
# 7. STATE LOADING & DIAGNOSTIC LOGGING
# =============================================================================

@patch("astra.core.legacy.UI")
def test_cmd_auto_fresh_start_output(mock_ui, mock_ctx):
    """When ctx.storage.load_state() returns None, fresh start info is logged."""
    mock_ctx.storage.load_state.return_value = None

    cmd_auto(mock_ctx, [])

    mock_ui.info.assert_any_call("No recorded state yet — this looks like a fresh start.")


@patch("astra.core.legacy.UI")
def test_cmd_auto_existing_state_passing_output(mock_ui, mock_ctx):
    """When prior state recorded tests as passing, formatted status is logged."""
    mock_ctx.storage.load_state.return_value = {
        "tests_passed": True,
        "last_action": "commit",
        "timestamp": "2026-08-30 18:00:00",
    }

    cmd_auto(mock_ctx, [])

    mock_ui.info.assert_any_call(
        "Last recorded action: commit (2026-08-30 18:00:00) — tests were passing."
    )


@patch("astra.core.legacy.UI")
def test_cmd_auto_existing_state_failing_output(mock_ui, mock_ctx):
    """When prior state recorded tests as failing, formatted status is logged."""
    mock_ctx.storage.load_state.return_value = {
        "tests_passed": False,
        "last_action": "sync",
        "timestamp": "2026-08-30 18:05:00",
    }

    cmd_auto(mock_ctx, [])

    mock_ui.info.assert_any_call(
        "Last recorded action: sync (2026-08-30 18:05:00) — tests were failing."
    )


# =============================================================================
# 8. EXCEPTION PROPAGATION INVARIANTS
# =============================================================================

def test_cmd_auto_propagates_test_runner_exception(mock_ctx):
    """Exceptions raised during test execution propagate without silent suppression."""
    mock_ctx.env.tests.run.side_effect = RuntimeError("Subprocess test runner crashed")

    with pytest.raises(RuntimeError, match="Subprocess test runner crashed"):
        cmd_auto(mock_ctx, [])


def test_cmd_auto_propagates_git_exception(mock_ctx):
    """Exceptions raised during git inspection propagate without silent suppression."""
    mock_ctx.env.git.has_uncommitted_changes.side_effect = OSError("Git repository index is locked")

    with pytest.raises(OSError, match="Git repository index is locked"):
        cmd_auto(mock_ctx, [])

def test_cmd_auto_cli_return_code_and_output(tmp_path: Path):
    """Real CLI invocation reaches the clean-tree auto-rule path."""
    subprocess.run(
        ["git", "init", "-q"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )

    (tmp_path / ".gitignore").write_text(
        "__pycache__/\n"
        ".pytest_cache/\n",
        encoding="utf-8",
    )

    test_file = tmp_path / "test_smoke.py"
    test_file.write_text(
        "def test_smoke():\n"
        "    assert True\n",
        encoding="utf-8",
    )

    subprocess.run(
        ["git", "add", ".gitignore", "test_smoke.py"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "astra-test@example.invalid"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "ASTRA Test"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "commit", "-qm", "fixture"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )

    env = dict(__import__("os").environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)

    result = subprocess.run(
        [sys.executable, "-m", "astra", "auto"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "Nothing to do" in result.stdout
