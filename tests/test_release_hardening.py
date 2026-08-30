from __future__ import annotations

from pathlib import Path

from astra.automation.hardening import run_release_hardening


def test_release_hardening_passes():
    report = run_release_hardening(Path("."))
    assert report.passed, report.render()


def test_release_hardening_contains_expected_checks():
    report = run_release_hardening(Path("."))
    names = {check.name for check in report.checks}

    assert "required-autonomy-files" in names
    assert "python-syntax" in names
    assert "prohibited-execution-patterns" in names
    assert "single-execution-authority" in names
    assert "bounded-execution" in names
    assert "single-replan-bound" in names
    assert "resume-fail-closed" in names
    assert "dry-run-execution-boundary" in names
    assert "recovery-authority-boundary" in names
