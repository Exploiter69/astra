from __future__ import annotations

import re


SAFE_COMMAND_PATTERNS_35 = (
    re.compile(r'^pytest(?:\s+-[A-Za-z0-9_=.-]+)*$'),
    re.compile(r'^python(?:3)?\s+-m\s+(?:pytest|py_compile|compileall)(?:\s+.*)?$'),
    re.compile(r'^python(?:3)?\s+-m\s+(?:ruff|mypy)(?:\s+.*)?$'),
    re.compile(r'^ruff\s+(?:check|format\s+--check)(?:\s+.*)?$'),
    re.compile(r'^mypy(?:\s+.*)?$'),
    re.compile(r'^node\s+--check\s+[^;&|`$]+$'),
    re.compile(r'^npm\s+(?:test|run\s+(?:test|lint|typecheck))(?:\s+.*)?$'),
    re.compile(r'^pnpm\s+(?:test|lint|typecheck)(?:\s+.*)?$'),
    re.compile(r'^yarn\s+(?:test|lint|typecheck)(?:\s+.*)?$'),
    re.compile(r'^go\s+(?:test|vet)(?:\s+.*)?$'),
    re.compile(r'^cargo\s+(?:test|check|clippy)(?:\s+.*)?$'),
    re.compile(r'^mvn\s+test(?:\s+.*)?$'),
    re.compile(r'^gradle\s+test(?:\s+.*)?$'),
    re.compile(r'^git\s+(?:status|diff|log|show)(?:\s+.*)?$'),
)


def allowed_unattended(command: str) -> bool:
    """Exact allow-list for unattended commands.

    Shell operators, expansion, chaining, subshells, and privilege
    escalation are not accepted.
    """
    x = command.strip()
    if not x or any(ch in x for ch in ('|', ';', '>', '<', '`', '$', '&', '\n', '\r')):
        return False
    # The allow patterns' trailing `(?:\s+.*)?$` matches on *any* character
    # Python's regex \s recognizes as whitespace — not just the plain space
    # used to separate real arguments. That includes ASCII tab/vertical-tab/
    # form-feed (which shlex.split, used downstream to actually invoke the
    # command, also treats as word separators — so e.g. a tab reproduces the
    # same argument-injection shape as the '&' bypass above) and a wide
    # range of Unicode whitespace besides. Blocklisting characters one at a
    # time is exactly how the '&' gap happened; reject every whitespace
    # character except the plain space explicitly instead.
    if any(ch != ' ' and ch.isspace() for ch in x):
        return False
    return any(pattern.fullmatch(x) for pattern in SAFE_COMMAND_PATTERNS_35)
