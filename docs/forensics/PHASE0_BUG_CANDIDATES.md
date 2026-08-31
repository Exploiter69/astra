# ASTRA — PHASE 0 BUG CANDIDATE ANALYSIS

Companion to `PHASE0_REPORT.md`. Covers the five live-repo bug candidates named in spec §36 Milestone 2, plus three further defects found during the audit.

**Verification status: all findings are from source inspection only.** The harness Bash safety classifier was unavailable throughout the audit session, so no candidate was reproduced by execution. Each entry carries an explicit reproduction recipe. Do not treat any of these as confirmed-by-test until the recipe has been run.

The Step 0 baseline has since been measured (`PHASE0_REPORT.md` §5.1): **163 passed, `compileall` clean, `tools/check.sh` PASS**. That does not validate anything below — it is the opposite. A fully green suite coexists with every defect in this document, which is direct evidence for the "invisible to the suite" analysis in B3 and B4 rather than a counterargument to it.

Nothing in this document has been fixed. Phase 0 is analysis only.

---

## B1 — Broad `git` allow-list permits file-writing invocations

Spec name: *"broad git --output allowlist behavior"*. **Confirmed present by inspection.**

`astra/security/command_policy.py:20`

```python
re.compile(r'^git\s+(?:status|diff|log|show)(?:\s+.*)?$'),
```

The trailing `(?:\s+.*)?$` accepts arbitrary arguments. `allowed_unattended` rejects shell metacharacters (`| ; > < ` $ &`, newlines, and every non-space whitespace character — lines 31-43), which is correct and blocks redirection. But `git diff` does not need shell redirection to write a file:

```
git diff --output=/path/to/file
```

`--output=<file>` is a git diff option (valid for `diff`, `log`, and `show`) that writes output directly to the named path. It contains no blocklisted character, so `allowed_unattended` returns `True`, and `run_safe_command` (`astra/execution/commands.py:19-27`) `shlex.split`s it and executes it for real. A command class documented as read-only can create or truncate an arbitrary file.

`--ext-diff` is a second concern: it enables the external diff driver configured in `.git/config`/`.gitattributes`, which is a repository-controlled path to running an arbitrary program.

**Reachability today.** Model-supplied commands are detect-only, so this is not currently a model-driven escape. The live route is the explicit `astra.py run-safe <command>` handler (`astra/core/legacy.py:1473-1488`), where the user typed the command themselves. `execute_verification` cannot reach it because it only ever runs candidates from the hardcoded `test_candidates` list. The defect is that the allow-list is broader than the contract it advertises — `legacy.py`'s header states "Only commands in the exact read/validation allow-list below can run unattended" — and it becomes a real escalation path the moment §21's tool registry or any model-driven command execution is wired up.

**Fix direction.** Move from prefix-plus-anything to explicit argument allow-listing per command (spec §9 `CommandRequest`: `logical_command_id`, `allow_list_id`, structured `arguments`). Raw argument strings should not be accepted at the trust boundary at all.

**Reproduce**
```
cd /tmp && mkdir -p b1 && cd b1 && git init -q
python3 -c "from astra.security.command_policy import allowed_unattended as a; print(a('git diff --output=/tmp/b1/written'), a('git diff --ext-diff'))"
# expected today: True True
```

---

## B2 — Same class: `ruff check --fix` and `mypy --junit-xml` mutate through the allow-list

**Confirmed present by inspection.** Same root cause as B1, different patterns.

`astra/security/command_policy.py:10`
```python
re.compile(r'^ruff\s+(?:check|format\s+--check)(?:\s+.*)?$'),
```
`ruff check --fix .` matches (`^ruff\s+check` then `(?:\s+.*)?$` absorbs ` --fix .`) and **rewrites source files in place**. The pattern's author clearly intended read-only linting — note the care taken to require `--check` for `format` — but `check --fix` slips through the same trailing wildcard.

`astra/security/command_policy.py:11`
```python
re.compile(r'^mypy(?:\s+.*)?$'),
```
`mypy --junit-xml <path>` writes an arbitrary file.

Fix direction and reachability are identical to B1. Worth noting that `pytest`, `go test`, and `cargo test` also execute arbitrary project code by design (via `conftest.py`, test binaries); that is inherent to running a verification suite and is not a defect, but it does mean the allow-list's security value rests entirely on the repository being trusted — which is precisely why worktree isolation (§12) matters before unattended operation.

**Reproduce**
```
python3 -c "from astra.security.command_policy import allowed_unattended as a; print(a('ruff check --fix .'), a('mypy --junit-xml /tmp/b2.xml'))"
# expected today: True True
```

---

## B3 — `save_state` destroys unrelated state, disabling the stale-workspace guard

Spec name: *"save_state state-preservation behavior"*. **Confirmed present by inspection. Highest severity of the eight.**

`astra/core/legacy.py:566-578`

```python
def save_state(self, action: str, tests_passed, **metadata) -> None:
    state = {
        'last_action': action,
        'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
        'tests_passed': tests_passed,
    }
    state.update(metadata)
    ...
    self.STATE_PATH.write_text(json.dumps(state, indent=2), encoding='utf-8')
```

It constructs a **new** dict and never calls `self.load_state()`. Every key not re-supplied as `**metadata` in that specific call is erased. Compare `_record_35` (`legacy.py:1396-1406`) and `save_memory_records` (`legacy.py:613`), which both load-then-update. Three of the four writers preserve; this one does not.

Two consequences.

**(a) Engineering memory is silently destroyed.** `engineering_memory` lives under the same key space (`legacy.py:583`). `astra.py memory add ...` persists a record; the next `pack`, `sync`, `diff`, or `apply` wipes it.

**(b) A security guard fails open.** `cmd_apply` calls `ctx.storage.save_state('apply', tests_passed=None)` at `legacy.py:1153` with **no metadata**, erasing `workspace_fingerprint`. `AutonomousTurnEngine.execute_turn` then reads:

```python
state = self.ctx.storage.load_state() ...
saved_fp = state.get("workspace_fingerprint")      # turn.py:134  -> None
...
if saved_fp and saved_fp != current_fp:            # turn.py:62   -> skipped
    return ... BlockReason.STALE_WORKSPACE
```

With `saved_fp is None` the STALE_WORKSPACE check is bypassed entirely. The chain is: `pack` (records a fingerprint) → `apply` (erases it) → `autopilot` no longer detects a drifted workspace. `BoundedAutonomousController._save_state` (`controller.py:121-125`) routes through the same destructive `save_state`, so an `autonomous-run` also clears the fingerprint and the memory store.

**Why the suite misses it.** `tests/test_autonomous_resume.py:210-214` patches `controller._save_state` to return `True`, and the turn-engine tests supply `ctx.storage.load_state` as a `MagicMock` returning a fixed dict. No test asserts state preservation across two real writes.

**Fix direction.** Make `save_state` load-then-update, matching the other three writers. Then add a regression test that writes a memory record, calls `save_state`, and asserts both `engineering_memory` and `workspace_fingerprint` survive. Consider collapsing all four writers into one owner — this bug is a direct consequence of having four.

**Reproduce**
```
cd /tmp && rm -rf b3 && mkdir b3 && cd b3 && git init -q
python3 - <<'PY'
from astra.core.legacy import Environment, StorageManager
from astra.memory.manager import EngineeringMemoryEngine
from astra.memory.models import MemoryCategory
s = StorageManager(Environment())
s.save_state('pack', None, workspace_fingerprint='FP1')
EngineeringMemoryEngine(s).add_record(MemoryCategory.CONTRACT,'t','stmt','ev')
print('before:', sorted(s.load_state()))
s.save_state('apply', None)                      # what cmd_apply does
after = s.load_state()
print('after :', sorted(after))
print('fingerprint kept:', 'workspace_fingerprint' in after)
print('memory kept    :', 'engineering_memory' in after)
PY
# expected today: both False
```

---

## B4 — Resume fingerprint is written empty and compared conditionally

Spec name: *"resume fingerprint correctness"*. **Confirmed present by inspection. Latent — not currently reachable.**

Two halves.

**Write side.** `astra/automation/controller.py:135-145` — `_finish` always persists an empty fingerprint:

```python
recorded = self._save_state(
    plan, ...
    workspace_fingerprint="",      # line 140
    status=result.status.value, ...
)
```

**Read side.** `astra/automation/controller.py:213-218` — the drift check is guarded on the stored value being truthy:

```python
if (
    state.workspace_fingerprint
    and observation.workspace_fingerprint != state.workspace_fingerprint
):
    return None, "Workspace changed since the persisted autonomous checkpoint."
```

An empty stored fingerprint means no comparison happens — fail-open, in a function whose stated contract is fail-closed.

**Why it is not currently exploitable.** Every status `_finish` writes is terminal, and all six `SessionTerminalStatus` values (`completed`, `failed`, `recovery_required`, `blocked`, `stopped_by_user`, `max_steps_exceeded` — `session_models.py:25-31`) appear in `_RESUME_BLOCKED` (`controller.py:48-55`), so a state written by `_finish` is rejected before the fingerprint check is reached. The mid-loop write at `controller.py:433-442` correctly stores the live fingerprint with `status="running"`. So the fail-open shape exists but nothing reaches it today.

That safety depends entirely on two string sets staying in sync. Adding one `SessionTerminalStatus` member without adding it to `_RESUME_BLOCKED` turns this into a live resume-without-verification path. It should be fixed as defence in depth, not deferred.

**Also here — `tests_passed` is corrupted.** `controller.py:121-125`:

```python
save_state(
    "autonomous-run",
    status == "completed",     # positional -> tests_passed
    autonomous_run=state.to_dict(),
)
```

Run completion is recorded as the test-pass flag. `cmd_status` (`legacy.py:890`) and `rule_failing_tests`' state display (`legacy.py:1255-1258`) both read `tests_passed` as a test result. A blocked run writes `tests_passed=False`; a completed one writes `True` regardless of what any test did.

**Fix direction.** Persist the real fingerprint in `_finish`; make the comparison unconditional (absent fingerprint → refuse resume); derive `_RESUME_BLOCKED` from the enum rather than duplicating literals; stop overloading `tests_passed`.

**Reproduce**
```
python3 - <<'PY'
from astra.automation.controller import BoundedAutonomousController as C
from astra.automation.session_models import SessionTerminalStatus as S
missing = [s.value for s in S if s.value not in C._RESUME_BLOCKED]
print("statuses not in _RESUME_BLOCKED:", missing)   # [] today -> latent, not live
PY
```
Then grep `controller.py:140` to confirm `workspace_fingerprint=""` is still present.

---

## B5 — Caller-supplied executable payloads are auto-authorized as low risk

Spec name: *"replan authorization"*. **Confirmed present by inspection.**

`astra/planning/autonomous.py:106-137` — the executable-payload branch of `create_plan`:

```python
steps.append(PlannedStep(
    ...
    evidence_refs=refs,          # may be empty
    risk=PlanRisk.LOW,           # line 116 — unconditional
    status=StepStatus.READY if index == 1 else StepStatus.PROPOSED,
    raw_response=raw,
))
...
return TaskPlan(..., risk=PlanRisk.LOW, ...)   # line 132 — unconditional
```

Compare the dry-run branch at line 164, which *is* evidence-gated:

```python
risk=PlanRisk.LOW if refs else PlanRisk.REVIEW,
```

So the path that **cannot** mutate anything is risk-gated on evidence, and the path that **does** mutate is not. Any caller-supplied `raw_response`/`patch` string becomes a `PlanRisk.LOW`, `StepStatus.READY` step with zero evidence required. `tests/test_autonomous_planner.py:82-96` asserts exactly this as intended behaviour, passing `evidence=[]` and expecting `plan.is_executable is True`.

This reaches the replan path unchanged: `orchestrator.run_goal` takes `replan_payloads` straight from user/model JSON (`legacy.py:2065-2067`, `cycle.py:120-123`) and hands them to `planner.replan` → `create_plan`. The module docstring calls itself an "evidence-grounded planner"; for executable payloads it is not.

Mitigation that does exist: every step still passes through `BoundedTaskSessionEngine` → `AutonomousTurnEngine.evaluate_preflight`, which independently re-derives risk from the detected artifact (`turn.py:91`) and re-checks the command policy. So `PlanRisk.LOW` is not the last word. But per spec §5.9 authorization should be a durable, deterministic decision — here the planner's authorization output is unconditioned on evidence, and §9's rule that raw payloads must not be treated as authorized instructions is not honoured at this layer.

**Secondary defect — `replan_limit_exceeded` is misreported.** `_blocked()` (`autonomous.py:40-51`) constructs a `TaskPlan` without `is_replanned=True`, so it defaults to `False`. The orchestrator's handler is:

```python
if replanned.is_replanned and replanned.is_blocked:      # orchestrator.py:207 — never fires
```

A second replan attempt therefore falls through to line 225 and is reported as *"Replan produced a dry-run plan without executable raw_response payloads"* rather than *replan limit exceeded*. The bound is still enforced (the plan has no steps, so `is_blocked` is `True` and the controller rejects it at `controller.py:238`); only the operator-facing reason is wrong. That matters for §28/§40, where the operator must understand why a run stopped without reading source.

**Fix direction.** Require evidence refs, or an explicit human authorization decision, before an executable step may be `PlanRisk.LOW`; carry `is_replanned` through `_blocked()`.

**Reproduce**
```
python3 - <<'PY'
from astra.planning.autonomous import EvidenceGroundedPlanner
from astra.planning.normalizer import normalize_task_goal
from astra.planning.models import RepositoryObservation, PlanRisk
obs = RepositoryObservation(is_repo=True, branch='b', head_commit='h',
    has_uncommitted_changes=False,
    project_profile={'test_candidates':['pytest']}, workspace_fingerprint='fp')
g = normalize_task_goal('anything at all')
p = EvidenceGroundedPlanner().create_plan(g, obs, [],
    executable_payloads=[{'raw_response':'diff --git a/x b/x'}])
print('plan risk:', p.risk, '| step risk:', p.steps[0].risk,
      '| evidence:', p.evidence_collected, '| refs:', p.steps[0].evidence_refs)
# expected today: PlanRisk.LOW, PlanRisk.LOW, (), ()
r1 = EvidenceGroundedPlanner().replan(g, obs, p, 0, 'failed', [])
r2 = EvidenceGroundedPlanner().replan(g, obs, r1, 0, 'again', [])
print('limit block_reason:', r2.metadata.get('block_reason'),
      '| is_replanned:', r2.is_replanned)   # replan_limit_exceeded, False <- misreport
PY
```

---

## B6 — Declared-file scope check normalizes away path traversal

Spec name: *"mutation-time path checks"*. **Confirmed present by inspection. Blocked downstream.**

`astra/automation/session.py:59-71`

```python
@staticmethod
def _norm(path: str) -> str:
    return Path(path).as_posix().lstrip("./")
```

`str.lstrip("./")` strips any leading run of the *characters* `.` and `/` — it does not strip the `"./"` prefix. Therefore:

| input | `_norm` output |
|---|---|
| `./x.py` | `x.py` (intended) |
| `../x.py` | `x.py` (**traversal erased**) |
| `../../etc/x.py` | `etc/x.py` |
| `.github/w.yml` | `github/w.yml` (**wrong file**) |

`_scope_check` compares artifact paths against the step's `declared_files` using this function on both sides. A step declaring `x.py` will therefore accept an artifact whose path is `../x.py`, and a step declaring `.github/w.yml` will not match its own file. The check whose entire purpose is enforcing declared scope can be satisfied by a path it is meant to reject.

**Why nothing escapes today.** Three independent layers block the traversal from landing: `detector.safe_relative_path` rejects `..` at detection (`detector.py:30-39`), `patch._clean_path` rejects `..` at patch construction (`patch.py:20-21`), and `git apply` refuses paths outside the work tree. So this is a broken check rather than a demonstrated escape — but it is the check that a future non-git workspace backend (§12) would rely on, and hidden-directory false-negatives are a live correctness bug now.

**Fix direction.** Use a real relative-path resolver that rejects `..` and absolute paths outright — reuse `detector.safe_relative_path`, which already implements this correctly, instead of a third path normalizer.

**Reproduce**
```
python3 -c "
from astra.automation.session import BoundedTaskSessionEngine as E
for p in ('./x.py','../x.py','../../etc/x.py','.github/w.yml'):
    print(repr(p), '->', repr(E._norm(p)))"
```

---

## B7 — No pre-mutation re-check when the tree is clean

**Confirmed present by inspection.** Spec §11: *"After checkpoint and immediately before mutation, re-check critical preconditions to detect races."*

`astra/core/legacy.py:1532-1590` (`_apply_artifact_non_interactive`). The second `apply_check` is inside `if dirty:`:

```python
dirty = bool(ctx.env.git.has_uncommitted_changes())
...
check_res = ctx.env.git.apply_check(patch_path)     # first check
...
if dirty:
    checkpoint_created = ...create_checkpoint(ctx)
    checkpoint_ref = find_checkpoint_ref(ctx)
    recheck_res = ctx.env.git.apply_check(patch_path)   # only on the dirty path
    ...
apply_res = ctx.env.git.apply(patch_path)           # mutation
```

On a clean tree there is no checkpoint *and* no re-verification, leaving a check-to-apply window with no race detection. The dirty path is well handled — the sequencing is asserted by `tests/test_autonomous_turn.py:380-415` (`events == ["apply_check", "checkpoint", "apply_check", "apply"]`), and the checkpoint-ref handling is correctly fail-closed. The clean path simply has no equivalent.

Impact is bounded: on a clean tree recovery is `git reset --hard`, and `execute_checkpoint_rollback` does exactly that when `checkpoint_created` is `False` (`recovery.py:65-70`). So this is a missing precondition re-check rather than a data-loss risk.

**Fix direction.** Re-run `apply_check` immediately before `git apply` on both paths, and record the workspace fingerprint at check time so the mutation aborts if it changed.

**Reproduce.** Inspect `legacy.py:1548-1590` and confirm `recheck_res` is reachable only under `if dirty:`. A behavioural test needs a concurrent modification between check and apply.

---

## B8 — `run_syntax_preflight` compiles unvalidated paths and writes bytecode

**Confirmed present by inspection.** Low severity.

`astra/execution/patch_safety.py:20-31, 99`

```python
for match in re.finditer(r'^\+\+\+ b/(.+)$', patch_content, re.MULTILINE):
    candidate = match.group(1).strip()
    ...
    p = Path(candidate)
    if p.suffix == '.py' and p.exists():
        paths.append(p)
...
py_compile.compile(str(f), doraise=True)
```

Paths are taken from the patch's `+++ b/` lines with no validation beyond suffix and existence — no traversal check, unlike `_clean_path` and `safe_relative_path` elsewhere. And `py_compile.compile` **writes** a `__pycache__/*.pyc` next to the target: a function named "preflight check" has a filesystem side effect, at a location derived from model-influenced input.

Practically constrained: this runs *after* `git apply` succeeded, so the paths were already accepted by git, and `.exists()` filters the rest. The concern is the pattern — an unvalidated path feeding a writing operation inside the trusted execution layer.

**Fix direction.** Run `candidate` through `safe_relative_path` before use, and prefer `compile(source, filename, 'exec')` on the file's text over `py_compile`, so the check has no side effect.

**Reproduce**
```
python3 -c "
from astra.execution.patch_safety import extract_patched_python_files as f
print(f('+++ b/../outside.py\n+++ b/astra/cli.py\n'))"
# note: no traversal rejection in the extraction step itself
```

---

## Summary

| ID | Area | Severity | Reachable today | Spec-named |
|---|---|---|---|---|
| B3 | state persistence / stale-workspace guard | High | Yes — `pack` → `apply` → `autopilot` | yes |
| B5 | planner authorization | Medium-High | Yes, mitigated by turn-engine re-derivation | yes |
| B1 | command allow-list breadth | Medium | Via `run-safe` only | yes |
| B2 | command allow-list breadth | Medium | Via `run-safe` only | (same class) |
| B6 | scope-check path normalization | Medium | Check is broken; traversal blocked downstream | yes |
| B4 | resume fingerprint | Medium | No — latent, guarded by enum/set overlap | yes |
| B7 | missing pre-mutation re-check | Low-Medium | Yes, on clean trees | no |
| B8 | preflight path validation / side effect | Low | Yes | no |

Suggested Milestone 2 order: **B3** first (only live fail-open on a security guard, plus silent data loss), then **B6** and **B4** (both small, both defence-in-depth in the isolation story), then **B5** (needs an authorization-model decision, so it may belong with Milestone 3's `AuthorizationDecision`), then **B1/B2** (belong with §21's tool registry — fixing the regexes piecemeal repeats the mistake that produced the `&` and non-space-whitespace gaps already documented in `command_policy.py:33-43`), then **B7/B8**.

Each fix requires, per §37: a reproduction first, a regression test that fails before the change, focused tests, full suite, real E2E, adversarial checks, `compileall`, diff inspection, an isolated commit, and a checkpoint update.
