# ASTRA — Current Development State

## Source of Truth

The Git repository, commits, tags, tests, and reproducible runtime evidence are authoritative.
This document is a development handoff/checkpoint, not a replacement for repository verification.

## Project

Name: ASTRA Engine
Repository: Exploiter69/astra
Local path: ~/astra-engine

## Immutable Baseline

Release tag: v1.0.0
Baseline commit: 45b254233c705917e0214241085e97542318e34d

The v1.0.0 tag must remain immutable and recoverable.

## Current State

Current branch: master
Last verified code commit: fb3f87cd767941439430d4251ef97bee92d6a2a4
Checkpoint commit: will be created separately after this checkpoint is verified
Current milestone: v1.1.0
Completed step: Step A
Next approved step: Step B

## Step A

Commit:
fb3f87cd767941439430d4251ef97bee92d6a2a4

Completed changes:

- Retired unused Artifact, ActionPlan, FileChange, CommandAction, RiskLevel abstractions.
- Preserved active FileArtifact, CommandArtifact, DetectedArtifact models.
- Retired unused LoopState module.
- Adopted LoopDecision in cmd_loop_35.
- Added architectural decision documentation.
- Added loop regression coverage.

## Verification

Baseline before Step A:
44 tests passing.

After Step A:
50 tests passing.

Step A-specific tests:
6 passed.

Adversarial suite:
50 tests passed.

compileall:
clean.

Security checks:
shell=True: zero matches
.git.run(): zero matches

Regression gate:
PASS

Working tree:
clean at the Step A verification point before creating this checkpoint.

## Security Invariants

These must remain true unless a future milestone explicitly changes the architecture and provides a stronger replacement:

- No shell=True.
- No .git.run().
- Model-proposed commands remain detect-only until a separately approved execution boundary exists.
- allowed_unattended() must not be casually weakened.
- Patch/file safety must remain intact.
- Checkpoint/rollback behavior must remain intact.
- v1.0.0 must remain recoverable.
- Tests must not be weakened to make unexpected changes pass.

## Current Milestone Scope

v1.1.0 is the structural foundation milestone.

Step A:
COMPLETE.

Step B:
NEXT.

Step B objective:
Extract the auto-rule pipeline from core/legacy.py into a dedicated automation/rules module while preserving behavior exactly.

Step B must not introduce:

- LLM/model/network integration
- autonomous command execution
- Telegram
- Oracle
- Kaggle
- queue/daemon
- self-repair
- self-modification
- execution-authority changes

## Development Discipline

For every change:

1. Inspect actual repository state.
2. Establish a baseline.
3. Make the smallest useful change.
4. Run focused tests.
5. Run the full suite.
6. Run relevant adversarial tests.
7. Run compile/static checks.
8. Re-check security invariants.
9. Inspect the actual Git diff.
10. Commit an isolated change.
11. Update this checkpoint.
12. Only then begin the next approved step.

If anything unexpected fails:
STOP and investigate.
Do not weaken tests or silently continue.

## Context Handoff

This file exists so another AI/session can continue ASTRA development after:

- context/token limits
- account changes
- browser changes
- model/provider changes
- session expiration

A new AI must verify important claims against the repository before acting.

## Known Issue / Version Discrepancy

Repository code has historically reported:

__version__ = "3.5.0"

while the Git release baseline is:

v1.0.0

This discrepancy remains unresolved unless repository evidence establishes the intended authoritative version semantics.

## Historical Infrastructure Direction

Long-term architecture may use:

- local lightweight model
- persistent Oracle environment
- optional heavy Kaggle inference
- model/provider routing
- persistent memory
- queue/orchestration
- Telegram interface
- bounded autonomous execution
- recovery/escalation
- eventually controlled self-improvement/self-repair

These are future/proposed capabilities unless explicitly implemented and verified.

## Next Action

Continue with v1.1.0 Step B only after this checkpoint is committed and verified.

END CHECKPOINT
