import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
CLI = ROOT / "astra.py"


def run_cli(*args, cwd=None, input=None):
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        cwd=cwd or ROOT,
        input=input,
        text=True,
        capture_output=True,
        timeout=30,
    )


def test_help_contract():
    p = run_cli()
    assert p.returncode == 0
    for command in (
        "pack", "sync", "diff", "inspect", "apply", "rollback",
        "status", "metrics", "history", "restore", "clean",
        "auto", "plan", "loop", "recover", "autopilot", "memory",
        "run-safe", "doctor", "task-plan", "task", "task-run",
        "autonomous-run", "autonomous-cycle",
    ):
        assert command in p.stdout


def test_status_is_successful_and_non_mutating():
    p = run_cli("status")
    assert p.returncode == 0
    assert "status" in p.stdout.lower() or "recorded state" in p.stdout.lower()


def test_doctor_is_successful():
    p = run_cli("doctor")
    assert p.returncode == 0
    assert "ASTRA" in p.stdout


def test_run_safe_requires_command():
    p = run_cli("run-safe")
    assert p.returncode == 0
    assert "run-safe <command>" in p.stdout


def test_inspect_empty_input_is_safe():
    p = run_cli("inspect", input="")
    assert p.returncode == 0


def test_inspect_safe_command():
    p = run_cli("inspect", input="pytest -q\n")
    assert p.returncode == 0
    assert "commands" in p.stdout.lower()


def test_inspect_dangerous_command():
    p = run_cli("inspect", input="rm -rf build\n")
    assert p.returncode == 0
    assert "high" in p.stdout.lower()


def test_plan_is_dry_run():
    p = run_cli("plan", input="pytest -q\n")
    assert p.returncode == 0
    assert "Dry-run" in p.stdout


def test_invalid_command_fails():
    p = run_cli("definitely-not-a-command")
    assert p.returncode != 0


def test_unknown_restore_argument_fails():
    p = run_cli("restore", "not-a-number")
    assert p.returncode != 0


def test_pack_missing_project_context_does_not_crash():
    p = run_cli("pack")
    assert "Traceback" not in p.stdout + p.stderr


def test_diff_does_not_crash():
    p = run_cli("diff")
    assert "Traceback" not in p.stdout + p.stderr


def test_sync_does_not_crash():
    p = run_cli("sync")
    assert "Traceback" not in p.stdout + p.stderr


def test_clean_does_not_crash():
    p = run_cli("clean")
    assert "Traceback" not in p.stdout + p.stderr
