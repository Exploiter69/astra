from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Protocol


class UIProtocol(Protocol):
    def info(self, msg: str) -> None: ...
    def success(self, msg: str) -> None: ...
    def tip(self, msg: str) -> None: ...
    def ask(self, msg: str) -> str: ...


class GitRuleEnv(Protocol):
    def has_uncommitted_changes(self) -> bool: ...
    def untracked_files(self, root: Path = Path('.')) -> list[Path]: ...


class TestRuleEnv(Protocol):
    def run(self) -> tuple[bool, str]: ...


class RuleEnv(Protocol):
    git: GitRuleEnv
    tests: TestRuleEnv


class RuleContext(Protocol):
    env: RuleEnv
    def read_clipboard(self) -> str: ...


@dataclass(frozen=True)
class AutoRuleDependencies:
    ctx: RuleContext
    ui: UIProtocol
    looks_like_diff: Callable[[str], bool]
    cmd_apply: Callable[[RuleContext, list[str]], None]
    cmd_sync: Callable[
        [RuleContext, list[str], Optional[tuple[bool, str]]],
        bool,
    ]
    cmd_diff: Callable[[RuleContext, list[str]], None]


@dataclass
class AutoState:
    ctx: RuleContext
    state: dict
    clip: str = ""
    tests_passed: Optional[bool] = None
    test_log: str = ""
    deps: AutoRuleDependencies | None = None


AUTO_RULES: list[Callable[[AutoState], bool]] = []


def auto_rule(func: Callable[[AutoState], bool]) -> Callable[[AutoState], bool]:
    """Appends `func` to the ordered rule pipeline. Rules run in registration
    order; the first one to return True stops the pipeline for this run."""
    AUTO_RULES.append(func)
    return func


@auto_rule
def rule_pending_patch(a: AutoState) -> bool:
    """A pending patch on the clipboard is almost always why you're back at
    the terminal — handle that before anything else touches the clipboard
    and overwrites it."""
    a.clip = a.ctx.read_clipboard()
    if a.clip.strip() and a.deps.looks_like_diff(a.clip):
        a.deps.ui.info("Detected what looks like a patch on your clipboard.")
        answer = a.deps.ui.ask("Apply it now? (y/n): ").strip().lower()
        if answer == 'y':
            a.deps.cmd_apply(a.ctx, [])
            return True
        a.deps.ui.info(
            "Skipping. Note: continuing past this will overwrite that clipboard content."
        )
    return False


@auto_rule
def rule_failing_tests(a: AutoState) -> bool:
    """Establish live state with a single test run; a failure is always the
    next thing to act on."""
    success, log = a.ctx.env.tests.run()
    a.tests_passed = success
    a.test_log = log
    if not success:
        a.deps.ui.tip(
            "Tests are failing — packaging the failure report now."
        )
        a.deps.cmd_sync(a.ctx, [], precomputed=(success, log))
        return True
    return False


@auto_rule
def rule_uncommitted_changes(a: AutoState) -> bool:
    has_changes = (
        a.ctx.env.git.has_uncommitted_changes()
        or bool(a.ctx.env.git.untracked_files())
    )
    if has_changes:
        a.deps.ui.success(
            "Tests are passing, and you have uncommitted changes."
        )
        answer = a.deps.ui.ask(
            "Copy a diff for review now? (y/n): "
        ).strip().lower()
        if answer == 'y':
            a.deps.cmd_diff(a.ctx, [])
        else:
            a.deps.ui.info(
                "Okay — run 'python astra.py diff' or 'sync' whenever you're ready."
            )
        return True
    return False


@auto_rule
def rule_nothing_to_do(a: AutoState) -> bool:
    """Backstop rule — always claims, so the pipeline always ends cleanly."""
    a.deps.ui.success(
        "Tests are passing and the working tree is clean. Nothing to do."
    )
    return True


def evaluate_auto_rules(a: AutoState) -> bool:
    for rule in AUTO_RULES:
        if rule(a):
            return True
    return False
