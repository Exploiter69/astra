# ASTRA — PHASE 0 FORENSIC REPORT (Milestone 0)

Scope: spec §36 Milestone 0 + §41 "First implementation session".
Method: read-only inspection of the live repository. No production file was created, modified, or deleted. No commit was made.

## 0. Baseline identity

| Fact | Value |
|---|---|
| Branch | `v1.10.0-rc1` |
| HEAD | `0a03371ab914dad8cc9d894db5700e56a10a720b` ("Add v1.10 final autonomous hardening") |
| Working tree | clean (`git status --porcelain` empty, `--untracked-files=all`) |
| Tracked files | 100 |
| Python / pytest | 3.14.7 / 9.0.3 |
| Measured baseline | 163 passed, `compileall` clean, `tools/check.sh` PASS (§5.1) |
| Immutable baseline tag | `v1.0.0` → `45b254233c705917e0214241085e97542318e34d` |
| Other tag | `astra-v1.1.0-stepb-final` |
| Branches | `master` (`b0ce867`) + `v1.2.0-rc1` … `v1.10.0-rc1`, all pushed to `origin` |

History is strictly linear: `197b14e` (release baseline) → … → `0a03371`. `master` is 9 commits behind `v1.10.0-rc1`; every `vX.Y.0-rc1` branch points at a single milestone commit.

## 1. Executive findings

Ranked by consequence.

1. **The entire autonomous stack is inert on ASTRA's own repository.** There is no `pyproject.toml`, `setup.py`, `requirements.txt`, or `pytest.ini`. `_project_profile_final_35` (`astra/core/legacy.py:1409`) derives `python` solely from the presence of one of those three files, and only that function populates `test_candidates`. With no marker: `language='unknown'`, `test_candidates=[]` → `EvidenceGroundedPlanner.create_plan` returns `_blocked(..., "no_verification_candidates")` (`astra/planning/autonomous.py:69`) and `AutonomousTurnEngine.evaluate_preflight` blocks with `NO_VERIFICATION_CANDIDATE` (`astra/automation/turn.py:100`). So `autopilot`, `task`, `task-run`, `autonomous-run`, and `autonomous-cycle` cannot execute against this repo at all. Every test that exercises them injects a synthetic profile (`{"test_candidates": ["pytest"]}`), so the suite cannot see this.
2. **The v1.10 "release hardening" gate is a source-string matcher, not a behavioural check** (`astra/automation/hardening.py`). It asserts invariants by testing for exact substrings — e.g. `"self.max_steps = min(max_steps, self.planner.max_steps)" not in controller` (line 231), `"AutonomousTurnEngine(self.ctx" in session` (line 185). It exempts itself from its own prohibited-pattern scan (line 151) and builds the forbidden patterns by concatenation (`"shell" + "=True"`, line 144) to avoid self-detection. `tests/test_release_hardening.py` asserts this report passes, making source text the release criterion. Renaming a local variable breaks the "security" gate; a genuine regression that preserves the string passes it. This is the self-referential-evaluator pattern §32/§34 prohibit. It also has **no CLI entry point** — it is reachable only from that one test.
3. **`StorageManager.save_state` destroys state it does not own** (`astra/core/legacy.py:566`). It builds a fresh dict and applies only the metadata passed in that call — it never loads existing state. Any call therefore erases `engineering_memory` and `workspace_fingerprint`. This has a security consequence, not just data loss: see B3 in `PHASE0_BUG_CANDIDATES.md`.
4. **The "independently replaceable domains" are re-export shims that depend on `core.legacy`.** Eleven modules import back into the legacy core, five of them at module top level (`automation/engine.py`, `execution/files.py`, `recovery/prompts.py`, `recovery/rollback.py`, `validation/detector.py`). The dependency arrow claimed by `README.md` is inverted for those, and `astra/automation/__init__.py → engine → core.legacy → astra.automation.rules` (imported at `legacy.py:2219`, i.e. the bottom of the file) is a live import cycle that only resolves because the last edge is a submodule import.
5. **`core/legacy.py` grew rather than shrank.** It is 2234 lines and holds the CLI entry point, command registry, all three environment adapters, `StorageManager`, `AppContext`, and 24 command handlers. `README.md` describes it as a "compatibility/behavior anchor while those boundaries are migrated"; in fact v1.4–v1.9 added five new command handlers (`task-plan`, `task`, `task-run`, `autonomous-run`, `autonomous-cycle`) directly into it.
6. **Five of the five spec-named bug candidates are confirmed present by inspection**, plus three further defects. Full detail in `PHASE0_BUG_CANDIDATES.md`.
7. **Duplicate authorities exist for state, clipboard, fingerprint, and project profile** — see §3 below. `astra/migrate_legacy.py` is a second *mutation* authority that rewrites source files outside the trusted engine.
8. **The engineering checkpoint has not been updated since v1.1.0 Step B.** `docs/handoff/CURRENT_STATE.md` still reads `Current branch: master`, `Last verified code commit: fa9cea0`, `Current milestone: v1.1.0`, `Next approved step: Step C` — nine milestones stale. `docs/decisions.md` documents only v1.1.0 Step A. Discipline step 12 ("update the engineering checkpoint") was not applied for v1.2 through v1.10.
9. **Four-way version identity conflict**: `astra/__init__.py` declares `__version__ = "3.5.0"`; the branch is `v1.10.0-rc1`; the release tag is `v1.0.0`; `README.md` and all CLI banners say "Astra 3.5". `CURRENT_STATE.md` records this as an unresolved known issue; it is still unresolved.

## 2. Architecture discrepancy list

### 2.1 Dependency inversion into `core.legacy`

Top-level (hard cycle risk):

| Module | Imports from `core.legacy` |
|---|---|
| `astra/automation/engine.py:1` | `cmd_autopilot_35`, `cmd_auto` |
| `astra/execution/files.py:4` | `cmd_apply` |
| `astra/recovery/prompts.py:1` | `cmd_recovery_text_35` |
| `astra/recovery/rollback.py:1` | `cmd_rollback` |
| `astra/validation/detector.py:1` | `_project_profile_final_35` |

Deferred / in-function (documented as circularity workarounds):

`execution/report.py:2,7` · `execution/untracked.py:5` · `execution/patch_safety.py:90` · `execution/transaction.py:22` (all for `UI`) · `planning/observation.py:49` (`_project_profile_final_35`, via `__import__`) · `automation/cycle.py:154` (dead — see 2.4)

`astra/core/legacy.py` in turn imports from `security`, `execution`, `planning`, `models`, `detection`, `memory`, and `automation`. The trusted core and its "replaceable" satellites are mutually dependent.

### 2.2 Missing packaging / project metadata

No `pyproject.toml`, `setup.py`, `setup.cfg`, `requirements.txt`, `pytest.ini`, `tox.ini`, or `.python-version`. Consequences: finding #1 above; imports work only because `astra.py` sits at the repo root or `PYTHONPATH` is set manually (several tests set `PYTHONPATH` explicitly, e.g. `tests/test_loop_decision.py:17`, `tests/test_auto_rules.py:398`); no pinned dependency set for reproducing the environment.

### 2.3 `tools/check.sh` depends on an unversioned fixture corpus outside the repository

**Corrected after measurement.** An earlier draft of this section claimed the gate "cannot pass on a clean checkout". That was wrong: `~/astra_test_lab` exists on the development machine and `bash tools/check.sh` passes all five steps (see §5.1).

The real, narrower issue: the "fixture matrix" step runs `tools/run_fixture_matrix.py "$HOME/astra_test_lab"`, which exits `2` when no `*/CHATBOT_RESPONSE.txt` fixtures are found there (`tools/run_fixture_matrix.py:9-11`), setting `fail=1`. That corpus lives outside the repository and is not versioned, so the regression gate is reproducible only on a machine where it has been provisioned by hand — a fresh clone, a second developer, or CI would fail at that step. This is a portability/reproducibility gap, not a broken gate, and it does not require code changes to `check.sh`.

### 2.4 Code shaped to satisfy the string gate

`astra/automation/cycle.py:151-158` — `_git_status` opens with a `try` block that imports `BoundedAutonomousOrchestrator as _` and `_project_profile_final_35`, assigns `_ = _project_profile_final_35`, and swallows all exceptions. Both imports are unused; the orchestrator is already imported at line 17 and used at line 144. This is vestigial code whose only plausible purpose is satisfying a substring check.

### 2.5 CLI registry inconsistencies

`CommandRegistry.DISPLAY_ORDER` (`legacy.py:321-324`) lists `'loop'` twice and omits five registered commands (`task-plan`, `task`, `task-run`, `autonomous-run`, `autonomous-cycle`), so they sort to the end of `--help`. Cosmetic only — the registry remains authoritative.

### 2.6 Spec components with no implementation

Entirely absent (expected at "NOT STARTED", recorded as the gap baseline): Task Store, durable Queue, Worker/lease/heartbeat, append-only Event ledger, Worktree/Workspace manager, Context Engine, Repository index/RepoMap, Model Gateway and adapters, Tool Registry, FailureClassifier, FailureSignature, RetryLedger, daemon/systemd, Telegram/Control API, resource budgets, observability views.

Durable state today is a single `.astra_state.json` written by four different code paths (§3), plus `.astra_history/` for clipboard archives. The task state machine of spec §8 exists only as three partially-overlapping enums: `TurnStatus`/`TurnLifecycleState` (`automation/decisions.py`), `SessionTerminalStatus`/`SessionLifecycleState` (`automation/session_models.py`), `AutonomousCycleState` (`automation/cycle.py`), and `StepStatus`/`PlannerDecisionState` (`planning/models.py`).

### 2.7 Memory taxonomy differs from spec §26

Spec asks for `FACT`, `DISCOVERY`, `DECISION`, `FAILURE_KNOWLEDGE`, `LESSON`. Categories in live use (observed via `astra/memory/models.MemoryCategory` call sites) are `CONTRACT`, `INVARIANT`, `SECURITY`, `FAILURE`, `CORRECTION`, `LESSON`. Not a defect — a mapping decision Milestone 11 must make explicitly.

## 3. Duplicate and dead code decisions

### 3.1 Competing implementations of the same responsibility

| Responsibility | Live implementation | Duplicate | Decision |
|---|---|---|---|
| Workspace fingerprint | `planning/planner._workspace_fingerprint` (used everywhere) | `workspace.Workspace.fingerprint` — same algorithm, own `subprocess` git calls | MERGE into one; the duplicate also bypasses `GitAdapter` |
| State persistence | `legacy.StorageManager` | `state.StateStore` — no callers | DELETE after confirming no external consumer |
| Clipboard | `legacy.ClipboardAdapter` | `clipboard.Clipboard` — no callers, own `subprocess` calls | DELETE |
| Project profile | `legacy._project_profile_final_35` (the only one producing `test_candidates`) | `planning/planner._project_profile` — overridden at `observation.py:49-52` | MERGE; resolve which is authoritative |
| Command policy | `security/command_policy.allowed_unattended` | `detection/shell.allowed_unattended` — thin wrapper | KEEP as wrapper or DELETE; do not let a second policy door diverge |

**Four writers of `.astra_state.json` with inconsistent semantics**: `StorageManager.save_state` (destructive — overwrites), `_record_35` (`legacy.py:1396`, load-then-update), `StorageManager.save_memory_records` (load-then-update), and `state.StateStore.update` (load-then-update, unused). This inconsistency is the root of bug B3.

### 3.2 Second mutation authority — `astra/migrate_legacy.py`

Writes source files directly (`path.write_text`, line 56) with its own `.astra_migration_backup` snapshot directory, no path validation, and no git checkpoint. This violates §2 ("Do not create a second mutation authority"). It is currently inert *and* broken: its `MIGRATIONS` entry expects `from ..core.legacy import _risk_summary_35 as risk_summary` in `astra/planning/risk.py`, which contains no imports at all, and its replacement target `..core.risk` does not exist (`astra/core/` holds only `legacy.py` and `__init__.py`). If it ever matched, it would write a broken import. **DEPRECATE with an explicit disable, then DELETE** — do not leave a latent source-rewriter in the tree.

`astra/migration.py` is a read-only AST audit script (no source writes) that writes `.astra_migration_plan.json` — a path **not** covered by `.gitignore`. KEEP or relocate to `tools/`; add the ignore entry.

### 3.3 Empty and stub modules

Completely empty (0 bytes), non-`__init__`: `astra/validation/go.py`, `java.py`, `javascript.py`, `rust.py`, `typescript.py`. Empty package inits: `astra/validation/__init__.py`, `astra/parsing/__init__.py`, `astra/security/__init__.py`, `astra/recovery/__init__.py`, `astra/execution/__init__.py`.

`astra/validation/generic.py` is `def validate(*args,**kwargs): return True,'No generic validator configured.'` — a stub that unconditionally reports success. `astra/plugins/__init__.py` is a docstring only.

The `astra/validation/` package is an 8-file scaffold in which one file does real work (`python.py`, 4 lines, duplicating the compile check already performed by `execution/patch_safety.run_syntax_preflight`) and nothing imports any of it except `tools/check.sh`'s import smoke test.

### 3.4 Deletion candidates and the evidence required

Per §3 of the spec, deletion requires: no live callers, no compatibility role, no test dependency representing intended behaviour, no migration requirement, and Git-history inspection. Static reference analysis (import graph over `astra/`, `tests/`, `tools/`) gives:

| Module | Referenced by | Classification |
|---|---|---|
| `automation/hardening.py` | `tests/test_release_hardening.py` only | REFACTOR — replace string matching with behavioural assertions; do not delete the intent |
| `automation/policies.py` | nothing | DEPRECATE (candidate DELETE) |
| `automation/engine.py` | `automation/__init__.py` only | DEPRECATE — also the cycle edge in 2.1 |
| `state.py`, `clipboard.py` | nothing | DELETE candidate (3.1) |
| `workspace.py` | `tests/test_package.py:8,58` | MERGE — has a real test, so behaviour is claimed |
| `recovery/diagnostics.py`, `recovery/prompts.py`, `recovery/rollback.py` | nothing | DEPRECATE |
| `execution/files.py` | nothing | DEPRECATE |
| `detection/diff.py`, `detection/files.py` | `diff.py` ← `tests/test_package.py:5` | `files.py` DELETE candidate; `diff.py` MERGE (pure re-export with a test) |
| `detection/json.py`, `detection/markdown.py` | `markdown.py` ← `tests/test_package.py:6` | as above |
| `detection/shell.py` | `tools/check.sh:30`, `tests/test_package.py:7` | KEEP for now (gate dependency) |
| `parsing/*` (4 modules) | nothing | DEPRECATE — all four are one-line delegations to `detection/detector` |
| `planning/normalize.py` | `tools/check.sh:31` | KEEP for now (gate dependency) |
| `validation/*` | `tools/check.sh` import smoke only | DELETE the 5 empty files; DEPRECATE the rest |
| `migrate_legacy.py` | nothing | DEPRECATE then DELETE (3.2) |
| `migration.py` | nothing | KEEP or relocate |
| `plugins/` | nothing | KEEP (declared extension point, zero cost) |

**No deletion should be executed in Phase 0.** Two prerequisites are unmet: the dynamic baseline has not been measured (§5), and `git log --follow` history inspection per §3 has not been performed for any of these paths. Both belong to the first approved implementation milestone.

`detect_response` (`legacy.py:800`) is a documented restoration — a compatibility wrapper that `tools/check.sh:28,55` and `tests/test_package.py:47` depend on to prove legacy/modular parity. It is a KEEP with a real compatibility role; the in-file comment recording why it was restored should be preserved.

## 4. Module classification

Full table in `PHASE0_MODULE_CLASSIFICATION.md`.

Summary over 62 production Python files: KEEP 27 · REFACTOR 9 · MERGE 6 · DEPRECATE 14 · DELETE-candidate 6 · UNKNOWN 0.

## 5. Baseline test / integration scorecard

### 5.1 Measured baseline (Step 0)

Measured manually on the development machine at `v1.10.0-rc1` / `0a03371`, working tree containing only this report set as untracked additions.

| Measurement | Result |
|---|---|
| Python | 3.14.7 |
| pytest | 9.0.3 |
| `python3 -m compileall -q astra` | PASS (exit 0) |
| `python3 -m pytest -q` | **163 passed** in 3.23s — 0 failed, 0 errors, 0 skipped |
| `bash tools/check.sh` | **PASS** |
| └ import/API smoke test | PASS |
| └ legacy detector references | PASS |
| └ legacy compatibility | PASS |
| `~/astra_test_lab` | EXISTS (fixture matrix therefore ran rather than skipping) |
| `git status` after the run | unchanged — only the 3 untracked `docs/forensics/` reports |

This baseline is green and is the reference point for every subsequent change. The run mutated no tracked file.

Two things it settles. The static inventory in §5.2 counted **163** test functions by reading every file; collection reports **163**, so the inventory is sound. And pytest 9.x means `[tool.pytest.ini_options] pythonpath` is available, so the packaging step in §7 needs no `conftest.py` fallback.

`CURRENT_STATE.md` still records the last checkpointed baseline as **69 tests passing at v1.1.0 Step B** (`fa9cea0`). The suite has therefore grown 69 → 163 across v1.2–v1.10 with no checkpoint update; that document must be refreshed to 163.

**Scope limit of this measurement.** A green suite does not validate the findings in this report. Every behavioural claim about a *defect* (§1 findings, B1–B8) remains derived from source inspection and is unreproduced — the harness Bash classifier was unavailable for the entire audit session. Notably, 163/163 pass while B3 and B4 are present, which corroborates rather than contradicts the "invisible to the suite" analysis in both entries.

Incidental: tests import `astra` without any packaging metadata because `python -m pytest` places the current directory on `sys.path`. Several tests additionally set `PYTHONPATH` explicitly for their subprocess children (e.g. `tests/test_loop_decision.py:17`, `tests/test_auto_rules.py:398`).

### 5.2 Static test inventory

163 test functions across 16 files — counted by reading every file, and confirmed by collection (§5.1).

| File | Tests | Boundary exercised |
|---|---|---|
| `test_autonomous_turn.py` | 34 | Real `AutonomousTurnEngine`, real `_apply_artifact_non_interactive`, real `execute_checkpoint_rollback`; `ctx` is a `MagicMock`, git is stubbed |
| `test_detection_hardening.py` | 20 | Real detector, pure functions — genuinely end-to-end for its layer |
| `test_auto_rules.py` | 19 | 18 mocked + 1 real CLI subprocess in a temp git repo |
| `test_autonomous_planner.py` | 13 | Real planner/evidence/memory; synthetic `RepositoryObservation` |
| `test_autonomous_cycle.py` | 10 | `orchestrator.run_goal` fully patched — facade state-mapping only |
| `test_engineering_memory.py` | 10 | Real `StorageManager` + real filesystem via `monkeypatch.chdir` |
| `test_package.py` | 9 | Mixed unit + one real temp git repo |
| `test_cli_stdin.py` | 7 | Real CLI subprocess, stdin |
| `test_autonomous_orchestrator.py` | 7 | `_components()` fully mocked — planner, collector, observer, controller all `MagicMock` |
| `test_task_session.py` | 8 | Real session engine; `execute_turn` patched |
| `test_loop_decision.py` | 6 | Real CLI subprocess in temp git repo |
| `test_autonomous_resume.py` | 6 | Controller with `MagicMock` ctx; `observe_repository`, `run_session`, and `_save_state` patched |
| `test_apply_cli.py` | 5 | Real CLI subprocess, real temp git repos, real patch application |
| `test_autonomous_controller.py` | 4 | `observe_repository` and `run_session` patched |
| `test_patch_generation.py` | 3 | Real CLI subprocess + real manifests |
| `test_release_hardening.py` | 2 | Asserts the string matcher passes against the repo |

### 5.3 Coverage assessment against spec §38

Real boundaries that **do** exist — 24 tests across 5 files drive the actual CLI via `subprocess` against real temporary Git repositories, applying real patches (`test_apply_cli.py`, `test_patch_generation.py`, `test_cli_stdin.py`, `test_loop_decision.py`, plus one in `test_auto_rules.py`). Milestone 1's "real temporary Git repositories" and "subprocess CLI coverage" are therefore partially delivered for the *apply/detect/loop* path, and `test_apply_cli.py` contains a genuine TOCTOU regression test for the stash-after-check window.

Where it fails spec §38 ("The suite must execute real boundaries rather than mocking away the system under test"): **the autonomous stack above the turn engine is verified only against mocks.** `test_autonomous_orchestrator.py` replaces `_components()` wholesale; `test_autonomous_cycle.py` patches `run_goal`; `test_autonomous_controller.py` and `test_autonomous_resume.py` patch `observe_repository` *and* `run_session`. `test_controller_selects_and_executes_one_step` asserts `result.succeeded` while the thing that would execute is a `MagicMock`. `test_resume_persists_after_successful_step` patches `controller._save_state` to return `True`, which is precisely why bug B3 is invisible to the suite.

Of the 25 required §38 scenarios, the following have **no** coverage: queue persistence, worker claim, process crash during run, restart/resume through a real process boundary, provider timeout, repeated equivalent failure, escalation, worker lease expiry, corrupted state handling, concurrent worker contention, resource budget exhaustion, Telegram control transition. Several of these are untestable until the corresponding component exists (§2.6). Scenarios with partial coverage: successful single-step mutation, test failure, rollback after failure, malformed artifact, path traversal attempt, cancellation (as user-decline only).

## 6. Bug candidate status

Five candidates named in spec §36 Milestone 2, all five located and analysed by inspection; three additional defects found. None reproduced by execution (§5.1). Detail, exact line references, and per-candidate reproduction recipes: `PHASE0_BUG_CANDIDATES.md`.

| ID | Candidate | Status |
|---|---|---|
| B1 | broad `git --output` allowlist behaviour | Confirmed present by inspection |
| B2 | (same class) `ruff check --fix`, `mypy --junit-xml` | Confirmed present by inspection |
| B3 | `save_state` state-preservation behaviour | Confirmed present; security-relevant fail-open chain identified |
| B4 | resume fingerprint correctness | Confirmed present; latent (not currently reachable) |
| B5 | replan authorization | Confirmed present; plus a misreported block reason |
| B6 | mutation-time path checks | Confirmed present in the scope check; blocked downstream |
| B7 | no pre-mutation re-check on a clean tree | Confirmed present by inspection |
| B8 | `run_syntax_preflight` writes `__pycache__` from unvalidated paths | Confirmed present by inspection |

## 7. Recommended entry point for the next session

Phase 0 stops here, per §41 step 8. The next session should begin with **one** approved milestone. Ordering recommendation, with reasons:

1. **Add packaging metadata** (`pyproject.toml` with `[tool.pytest.ini_options]`; pytest 9.0.3 confirms `pythonpath` is available). Smallest possible change; unblocks finding #1, which currently makes the whole autonomous stack a no-op on its own repository, and makes the baseline reproducible. Prerequisite for honest verification of everything else.
2. **Refresh `CURRENT_STATE.md`** to `v1.10.0-rc1` / `0a03371` and to the measured 163-test baseline in §5.1. The checkpoint is nine milestones stale and still points a new session at Step C on `master`.
3. **Milestone 2 fixes B3 then B5/B6**, each as an isolated commit with a regression test that fails before the fix. B3 first: it is a live fail-open on the stale-workspace guard and it silently destroys engineering memory.
4. **Replace `hardening.py`'s string matching with behavioural assertions** before trusting any further "release ready" signal, and give it a CLI entry point so it is actually runnable.

Milestone 1 (real test depth) and Milestone 3 (ArtifactBundle) should not begin until 1–3 are done: the former needs a measured baseline, the latter needs the duplicate-authority questions in §3.1 resolved so the artifact boundary is not built on top of two competing state writers.
