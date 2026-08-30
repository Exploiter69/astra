import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def run_loop(workspace: Path, content: str) -> subprocess.CompletedProcess[str]:
    response = workspace / "_loop_input.txt"
    response.write_text(content, encoding="utf-8")

    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT)

    return subprocess.run(
        [sys.executable, "-m", "astra", "loop", str(response)],
        cwd=workspace,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def isolated_workspace(tmp_path: Path) -> Path:
    subprocess.run(
        ["git", "init", "-q"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    return tmp_path


def assert_success(result: subprocess.CompletedProcess[str]) -> str:
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_loop_decision_initialization():
    from astra.core.legacy import LoopDecision

    decision = LoopDecision(
        action="test_action",
        confidence=0.95,
        reason="Testing structured decision wiring",
        requires_confirmation=True,
    )

    assert decision.action == "test_action"
    assert isinstance(decision.confidence, float)
    assert decision.confidence == 0.95
    assert decision.reason == "Testing structured decision wiring"
    assert decision.requires_confirmation is True


def test_loop_branch_empty(isolated_workspace: Path):
    stdout = assert_success(run_loop(isolated_workspace, ""))

    assert "ASTRA 3.5 LOOP" in stdout
    assert "Next action:           wait" in stdout
    assert "Confidence:            100%" in stdout
    assert "Reason:                Clipboard is empty." in stdout
    assert "Confirmation:" not in stdout


def test_loop_branch_stale(isolated_workspace: Path):
    (isolated_workspace / ".astra_state.json").write_text(
        json.dumps({"workspace_fingerprint": "forced_stale_fingerprint"}),
        encoding="utf-8",
    )

    stdout = assert_success(
        run_loop(isolated_workspace, "Valid content to bypass empty check")
    )

    assert "ASTRA 3.5 LOOP" in stdout
    assert "Stale:                 YES" in stdout
    assert "Next action:           rebase_response" in stdout
    assert "Confidence:            99%" in stdout
    assert "Reason:                Workspace changed since the recorded model context." in stdout
    assert "Confirmation:          REQUIRED" in stdout


def test_loop_branch_unknown(isolated_workspace: Path):
    stdout = assert_success(
        run_loop(isolated_workspace, "Just random text without recognized code.")
    )

    assert "ASTRA 3.5 LOOP" in stdout
    assert "Next action:           inspect" in stdout
    assert "Reason:                Response is not confidently actionable." in stdout
    assert "Confirmation:" not in stdout


def test_loop_branch_unsafe_command(isolated_workspace: Path):
    content = "Here is a command:\n```bash\nrm -rf /\n```\n"

    stdout = assert_success(run_loop(isolated_workspace, content))

    assert "ASTRA 3.5 LOOP" in stdout
    assert "Next action:           review" in stdout
    assert "Reason:                Unsafe or unknown commands require explicit review." in stdout
    assert "Confirmation:          REQUIRED" in stdout


def test_loop_branch_plan(isolated_workspace: Path):
    content = (
        "```diff\n"
        "--- a/test.txt\n"
        "+++ b/test.txt\n"
        "@@ -1,1 +1,1 @@\n"
        "-old\n"
        "+new\n"
        "```"
    )

    stdout = assert_success(run_loop(isolated_workspace, content))

    assert "ASTRA 3.5 LOOP" in stdout
    assert "Next action:           plan" in stdout
    assert "Reason:                A recognized artifact is ready for a dry-run plan." in stdout
    assert "Confirmation:" not in stdout
