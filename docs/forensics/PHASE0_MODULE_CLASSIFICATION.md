# ASTRA — PHASE 0 MODULE CLASSIFICATION

Companion to `PHASE0_REPORT.md`. Scope: every tracked production Python file (62), plus tooling and docs.

Classification per spec §3: KEEP · MERGE · REFACTOR · DEPRECATE · DELETE · UNKNOWN.

**No file is approved for deletion by this document.** Spec §3 requires Git-history inspection and a measured test baseline before any deletion; neither was completed in Phase 0 (see `PHASE0_REPORT.md` §5.1). "DELETE-cand" below means "meets the no-live-caller test; still needs history inspection and a green measured baseline".

"Inbound" = referencing call sites found by import-graph analysis over `astra/`, `tests/`, `tools/`, and `astra.py`.

## Entry points and core

| File | LOC | Inbound | Class | Notes |
|---|---|---|---|---|
| `astra.py` | 4 | user | KEEP | 3-line shim to `astra.cli:main` |
| `astra/__init__.py` | 2 | package | REFACTOR | `__version__ = "3.5.0"` conflicts with branch `v1.10.0-rc1` and tag `v1.0.0`. Resolve version semantics. |
| `astra/__main__.py` | 4 | `python -m astra` | KEEP | |
| `astra/cli.py` | 23 | `astra.py`, `__main__` | KEEP | Thin passthrough; owns the piped-stdin `inspect` special case |
| `astra/core/__init__.py` | 1 | package | KEEP | Docstring only |
| `astra/core/legacy.py` | 2234 | everything | REFACTOR | The real CLI, registry, 3 adapters, `StorageManager`, `AppContext`, 24 handlers. Contains bug B3 (`save_state`), B7 (`_apply_artifact_non_interactive`). Split along adapter / storage / command lines — but not before the artifact boundary is designed, and never by weakening its safety primitives. |

## Security and execution (trusted core — §31 protected surface)

| File | LOC | Inbound | Class | Notes |
|---|---|---|---|---|
| `astra/security/__init__.py` | 0 | — | KEEP | Empty package init |
| `astra/security/command_policy.py` | 45 | legacy, execution, automation, detection | REFACTOR | Contains B1/B2: the allow-list admits file-writing invocations (`git diff --output=`, `ruff check --fix`, `mypy --junit-xml`) despite a read-only/validation contract. The character blocklist and non-space-whitespace rejection are sound and must be preserved. |
| `astra/execution/__init__.py` | 0 | — | KEEP | Empty package init |
| `astra/execution/commands.py` | 41 | legacy, verification | KEEP | `shlex.split` + `subprocess.run`, no shell, timeout, policy-gated. Sound. |
| `astra/execution/patch.py` | 76 | legacy | KEEP | `_clean_path` rejects absolute/`~`/drive-letter/`..`. Correct second line of defence. |
| `astra/execution/patch_safety.py` | 112 | legacy, execution/files | REFACTOR | `sanitize_patch` is sound and carries hard-won regression comments. Contains B8: `run_syntax_preflight` compiles paths taken from `+++ b/` with only suffix/existence checks, and `py_compile` writes `__pycache__` as a side effect of a "check". |
| `astra/execution/transaction.py` | 34 | legacy | KEEP | `create_checkpoint`; deferred `UI` import documented |
| `astra/execution/report.py` | 24 | legacy | KEEP | Presentation only |
| `astra/execution/untracked.py` | 39 | legacy | KEEP | Applies secret/exclusion filters to untracked files |
| `astra/execution/files.py` | 9 | none | DEPRECATE | Re-exports `_make_unified_patch`/`sanitize_patch`/`run_syntax_preflight` and wraps `legacy.cmd_apply`. Top-level inversion edge (§2.1). |

## Detection and parsing

| File | LOC | Inbound | Class | Notes |
|---|---|---|---|---|
| `astra/detection/__init__.py` | 1 | — | KEEP | Re-exports `detect` |
| `astra/detection/detector.py` | 648 | legacy, parsing, detection/*, tests, tools | KEEP | The real trusted parser. `safe_relative_path` correctly rejects traversal. Heredoc/pipeline/subshell handling is substantive and well covered (20 tests). Do not rewrite. |
| `astra/detection/shell.py` | 7 | `tools/check.sh:30`, `tests/test_package.py:7` | KEEP | Gate dependency. Note it exposes a second `allowed_unattended` door (wrapper only — no divergence today). |
| `astra/detection/diff.py` | 1 | `tests/test_package.py:5` | MERGE | Pure one-line re-export of `looks_like_diff` |
| `astra/detection/markdown.py` | 4 | `tests/test_package.py:6` | MERGE | Independent `FENCE` regex duplicating `detector.FENCE_RE` |
| `astra/detection/files.py` | 1 | none | DELETE-cand | One-line re-export of `safe_relative_path`; does nothing |
| `astra/detection/json.py` | 5 | none | DELETE-cand | Duplicate manifest sniffing, weaker than `detector._parse_json` |
| `astra/parsing/__init__.py` | 0 | — | KEEP | Empty package init |
| `astra/parsing/code_parser.py` | 2 | none | DEPRECATE | One-line delegation to `detector._extract_fenced_files` |
| `astra/parsing/command_parser.py` | 2 | none | DEPRECATE | ditto `_extract_commands` |
| `astra/parsing/diff_parser.py` | 3 | none | DEPRECATE | ditto `looks_like_diff` |
| `astra/parsing/manifest_parser.py` | 7 | none | DEPRECATE | ditto `_parse_json`/`_manifest_from_obj`/`_parse_yaml_manifest` |

The whole `parsing/` package is four unused delegations. Spec §2 lists "parsing" as a foundation to preserve — the *implementation* to preserve is `detection/detector.py`, not this shim layer.

## Models

| File | LOC | Inbound | Class | Notes |
|---|---|---|---|---|
| `astra/models/__init__.py` | 1 | — | REFACTOR | `from .artifacts import *` — replace the star import with an explicit `__all__` |
| `astra/models/artifacts.py` | 36 | detector, patch, planner, legacy, tests | KEEP | `FileArtifact`/`CommandArtifact`/`DetectedArtifact`. Mutable dataclasses; candidate to freeze when the ArtifactBundle boundary lands (Milestone 3). |

## Planning

| File | LOC | Inbound | Class | Notes |
|---|---|---|---|---|
| `astra/planning/__init__.py` | 46 | — | KEEP | Explicit `__all__`; the best-formed package init in the tree |
| `astra/planning/models.py` | 150 | planning, automation, tests | KEEP | Frozen dataclasses, `MappingProxyType` metadata, real validation in `__post_init__`. `TaskPlan.is_executable` correctly guards the empty-steps case. |
| `astra/planning/autonomous.py` | 295 | controller, orchestrator, legacy, tests | REFACTOR | Contains B5: `executable_payloads` are assigned `PlanRisk.LOW` unconditionally with no evidence requirement, while the dry-run path is evidence-gated. Also `__import__("hashlib")` inline at line 266 despite `hashlib` imported at line 5. |
| `astra/planning/planner.py` | 146 | legacy, observation, tests | MERGE | Owns the live `_workspace_fingerprint` (KEEP that) and a `_project_profile` that `observation.py` overrides (MERGE that — see `PHASE0_REPORT.md` §3.1) |
| `astra/planning/observation.py` | 65 | controller, orchestrator, legacy | REFACTOR | Reaches into `core.legacy` via `__import__` (line 49) and silently prefers the legacy profile, making `planner._project_profile` dead in this path. `relevant_files` hardcodes `astra/` and `tests/`. |
| `astra/planning/evidence.py` | — | orchestrator, legacy, tests | KEEP | Verified-memory-only evidence collection |
| `astra/planning/normalizer.py` | — | orchestrator, legacy, tests | KEEP | `normalize_task_goal` |
| `astra/planning/risk.py` | 13 | planner | KEEP | Pure risk aggregation. Note: `migrate_legacy.py` targets a line here that does not exist. |
| `astra/planning/normalize.py` | 5 | `tools/check.sh:31` | KEEP | Gate dependency only. Confusingly near-identical in name to `normalizer.py` with an unrelated purpose (`normalize` = `detect`). RENAME candidate. |

## Automation

| File | LOC | Inbound | Class | Notes |
|---|---|---|---|---|
| `astra/automation/__init__.py` | 1 | package | REFACTOR | `from .engine import AutomationEngine` creates the import cycle in §2.1. Make it empty or lazy. |
| `astra/automation/decisions.py` | 101 | turn, session, controller, legacy, tests | KEEP | Frozen result/enum types. Clean. |
| `astra/automation/turn.py` | 337 | session, legacy, tests | KEEP | The mutation-authority gate. Fail-closed throughout: no `apply_fn` → blocked, no `confirm_fn` → blocked, no observed fingerprint change → rollback. Best-engineered module in the repo. Its stale-workspace guard is what B3 disables. |
| `astra/automation/verification.py` | 95 | turn | KEEP | Re-checks `allowed_unattended` even when the plan claims safe. Correct defence in depth. |
| `astra/automation/session.py` | 276 | controller, legacy, tests | REFACTOR | Contains B6: `_norm` uses `str.lstrip("./")`, which strips a character *set*, not the `"./"` prefix — so `../x.py` normalises to `x.py` and the declared-file scope check can be satisfied by a path it should reject. |
| `astra/automation/session_models.py` | 117 | session, controller, legacy, tests | KEEP | |
| `astra/automation/decomposition.py` | — | session, controller, legacy, tests | KEEP | `DEFAULT_MAX_STEPS = 5` |
| `astra/automation/controller.py` | 482 | orchestrator, tests | REFACTOR | Contains B4: `_finish` always persists `workspace_fingerprint=""` and `_resume_start` only compares when non-empty (fail-open shape); `_save_state` passes `status == "completed"` as the `tests_passed` field, corrupting a value `cmd_status`/`cmd_auto` consume. |
| `astra/automation/orchestrator.py` | 267 | cycle, legacy, tests | REFACTOR | `replan_limit_exceeded` is misreported: `_blocked()` returns `is_replanned=False`, so the line-207 branch never fires and the case falls through to the "dry-run plan" message. |
| `astra/automation/cycle.py` | 255 | legacy, tests | REFACTOR | Remove the dead `_git_status` try-block (lines 151-158, §2.4). Otherwise a thin, correct facade. |
| `astra/automation/recovery.py` | 117 | turn, legacy, tests | KEEP | Refuses `reset` when `checkpoint_created` but ref unknown — correctly fail-closed. |
| `astra/automation/resume_state.py` | 76 | controller, tests | KEEP | Schema-versioned frozen state with real validation |
| `astra/automation/rules.py` | 138 | legacy (bottom import) | KEEP | The v1.1.0 Step B extraction; Protocol-typed, 19 tests |
| `astra/automation/hardening.py` | 381 | `tests/test_release_hardening.py` | REFACTOR | Substring matching presented as a security gate; self-exempting; no CLI entry point. Replace assertions with behavioural checks. Keep the *intent* (§31 protected-surface auditing). |
| `astra/automation/policies.py` | 4 | none | DEPRECATE | `requires_confirmation(plan)` — superseded by `turn.evaluate_preflight` |
| `astra/automation/engine.py` | 5 | `automation/__init__.py` | DEPRECATE | Wraps `legacy.cmd_autopilot_35`/`cmd_auto`; sole reason for the import cycle |

## Memory

| File | LOC | Inbound | Class | Notes |
|---|---|---|---|---|
| `astra/memory/__init__.py` | 19 | — | KEEP | Explicit `__all__` |
| `astra/memory/manager.py` | — | legacy, session, turn, evidence, tests | KEEP | Verified/unverified separation enforced; 10 real-filesystem tests |
| `astra/memory/models.py` | — | manager, legacy, tests | KEEP | Category taxonomy differs from spec §26 — a mapping decision for Milestone 11, not a defect |

Memory records live inside `.astra_state.json` under `engineering_memory` and are therefore collateral damage of bug B3.

## Validation

| File | LOC | Inbound | Class | Notes |
|---|---|---|---|---|
| `astra/validation/__init__.py` | 0 | — | KEEP | Empty package init |
| `astra/validation/python.py` | 4 | none | DEPRECATE | Duplicates `patch_safety.run_syntax_preflight`'s compile check |
| `astra/validation/generic.py` | 1 | none | DEPRECATE | Unconditionally returns success — a stub that could mislead a future caller |
| `astra/validation/detector.py` | 1 | none | DEPRECATE | Re-export of `legacy._project_profile_final_35`; top-level inversion edge |
| `astra/validation/go.py` | 0 | none | DELETE-cand | Empty file |
| `astra/validation/java.py` | 0 | none | DELETE-cand | Empty file |
| `astra/validation/javascript.py` | 0 | none | DELETE-cand | Empty file |
| `astra/validation/rust.py` | 0 | none | DELETE-cand | Empty file |
| `astra/validation/typescript.py` | 0 | none | DELETE-cand | Empty file |

Real validation lives in `execution/patch_safety.py` and `automation/verification.py`. This package is an unfilled scaffold.

## Standalone adapters and migration modules

| File | LOC | Inbound | Class | Notes |
|---|---|---|---|---|
| `astra/state.py` | 14 | none | DELETE-cand | `StateStore` — second state persistence implementation |
| `astra/workspace.py` | 28 | `tests/test_package.py:8,58` | MERGE | `Workspace.fingerprint` duplicates `planner._workspace_fingerprint`; also calls `git` directly, bypassing `GitAdapter` |
| `astra/clipboard.py` | 18 | none | DELETE-cand | Second clipboard adapter; `shutil.which` probing is arguably better than the live `WAYLAND_DISPLAY` check — fold the improvement into `ClipboardAdapter` before removing |
| `astra/plugins/__init__.py` | 1 | none | KEEP | Declared extension point, docstring only, zero cost |
| `astra/migration.py` | 176 | none | KEEP | Read-only AST audit script. Writes `.astra_migration_plan.json`, which is **not** in `.gitignore`. Relocate to `tools/` and add the ignore entry. |
| `astra/migrate_legacy.py` | 86 | none | DEPRECATE | **Second mutation authority** (§2 violation): rewrites source files with no path validation and no git checkpoint. Inert *and* broken — its match target no longer exists and its replacement target `..core.risk` never existed. Disable explicitly, then delete. |

## Tooling and documentation

| File | LOC | Class | Notes |
|---|---|---|---|
| `tools/check.sh` | 87 | KEEP | Passes all five steps on the development machine (measured — `PHASE0_REPORT.md` §5.1). Its fixture-matrix step depends on `$HOME/astra_test_lab`, which is unversioned and outside the repo, so the gate is not reproducible on a fresh clone or in CI. Optional future hardening: version a minimal fixture corpus, or make that step skip-if-absent. No change required now. |
| `tools/run_fixture_matrix.py` | 19 | KEEP | Read-only detector matrix runner |
| `README.md` | 31 | REFACTOR | Says "Astra 3.5"; describes `core/legacy.py` as being migrated away from when it grew through v1.9; truncated — ends at a bare `## Important` heading with no content; omits every command added after v1.3 |
| `docs/decisions.md` | 15 | REFACTOR | Covers only v1.1.0 Step A; nine milestones of decisions unrecorded |
| `docs/handoff/CURRENT_STATE.md` | 176 | REFACTOR | Stale at v1.1.0 Step B / branch `master` / commit `fa9cea0`. Actively misleading as a handoff document: a new session reading it would target Step C on `master`. Highest-priority doc fix. |
| `.gitignore` | 5 | REFACTOR | Add `.astra_migration_plan.json`, `.astra_migration_backup/`, `temp.patch` |

## Counts

| Class | Count |
|---|---|
| KEEP | 27 |
| REFACTOR | 9 |
| MERGE | 6 |
| DEPRECATE | 14 |
| DELETE-cand | 6 |
| UNKNOWN | 0 |

62 production Python files. No UNKNOWN remains: every file was opened and read during this audit.
