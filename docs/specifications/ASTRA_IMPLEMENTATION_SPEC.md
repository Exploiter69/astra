# ASTRA — IMPLEMENTATION SPECIFICATION

Status: FINAL IMPLEMENTATION SPECIFICATION CANDIDATE
Current foundation: v1.10.0-rc1
Implementation status: NOT STARTED
Repository target: ~/astra-engine
Primary objective: reliable unattended engineering progress on a low-cost/self-hosted stack

## 0. IMPLEMENTATION CONTRACT

Claude Code is the implementation agent. It must implement this specification, not redesign ASTRA while coding.

Repository truth wins over this document. Before changing a component, Claude Code must inspect the live implementation, call sites, tests, and Git history.

Required discipline for every production change:

1. establish baseline
2. inspect call sites and current behavior
3. make the smallest useful change
4. add/adjust tests
5. run focused tests
6. run full suite
7. run real integration/E2E tests
8. run adversarial/security checks
9. run compile/static checks
10. inspect diff
11. commit an isolated milestone
12. update the engineering checkpoint

Unexpected failures are blockers. Never weaken assertions, delete tests, or hide errors to make a milestone pass.

No production implementation in this specification is presumed to exist today unless verified in the live repository.

---

# 1. TARGET ASTRA IDENTITY

ASTRA is a local-first, model-independent, asynchronous autonomous software-engineering operating system.

Primary user promise:

> Give ASTRA an engineering task before leaving. Return later to verified progress or a precise, recoverable explanation of why work stopped.

Core principles:

- MODEL = intelligence, not authority
- PLANNER = reasoning, not mutation
- MEMORY = information, not permission
- WORKER = process, not model
- ENGINE = trusted mutation authority
- WORKTREE = isolation boundary
- ENGINEERING RUN = durable unit of work
- EVENTS = durable evidence trail
- HUMAN = final authority

---

# 2. CURRENT V1.10 FOUNDATION TO PRESERVE

Preserve and reuse the proven foundation where applicable:

- detection
- parsing
- patch generation/application
- path safety
- command policy
- transaction/checkpoint/rollback
- verification
- Git integration
- engineering memory foundations
- existing planning/execution scaffolding
- existing fail-closed behavior
- existing release hardening

Do not rewrite the trusted execution core simply to make the architecture aesthetically cleaner.

Do not create a second mutation authority.

---

# 3. REPOSITORY CLEANUP GATE

Before implementing new runtime features, perform a live module audit of the current repository.

Current known areas from the supplied v1.10 tree include:

- astra/core/legacy.py
- astra/automation/*
- astra/planning/*
- astra/execution/*
- astra/security/*
- astra/recovery/*
- astra/memory/*
- astra/parsing/*
- astra/detection/*
- astra/validation/*
- astra/models/*
- astra/plugins/*
- migration compatibility modules

For every module, classify:

KEEP
MERGE
REFACTOR
DEPRECATE
DELETE
UNKNOWN

Deletion requires:

- no live callers
- no required compatibility role
- no test dependency that represents intended behavior
- no historical migration requirement
- Git-history inspection

Do not delete a file merely because it is small, old, or looks like a shim.

---

# 4. ARCHITECTURE LAYERS

Final logical architecture:

Human Interfaces
→ Ingestion
→ Task Store
→ Durable Queue
→ Worker Lease
→ Engineering Run
→ Workspace/Worktree/Sandbox
→ Context Engine
→ Model Gateway
→ Planner
→ Structured Artifact
→ Validation/Authorization
→ Trusted Execution Engine
→ Verification
→ Failure Classification
→ RetryLedger
→ Commit/Rollback/Escalation
→ Events/Memory/Report

The implementation may place multiple logical components in fewer files where that reduces complexity, but responsibilities must remain explicit.

---

# 5. COMPONENT OWNERSHIP

## 5.1 Ingestion

Owns:

- parsing CLI/API/Telegram requests
- validating task envelope syntax
- assigning task IDs
- rejecting malformed requests

Does NOT own:

- repository mutation
- model calls
- retry decisions

## 5.2 Task Store

Owns durable task identity and task-level lifecycle.

Suggested fields:

- task_id
- source
- goal
- repository
- priority
- created_at
- requested_by
- state
- cancel_requested
- deadline
- policy_profile

## 5.3 Queue

Owns:

- ordering
- priority
- claimability
- leases
- worker assignment
- heartbeat
- infrastructure retry

Queue must not own coding/diagnostic retry decisions.

## 5.4 Worker

Owns process-level execution lifecycle:

- claim run
- heartbeat
- create/open worktree
- invoke run engine
- persist progress
- release/finish lease
- detect/recover from infrastructure failure

Worker is not an LLM.

## 5.5 Engineering Run Engine

Owns the durable engineering state machine.

It coordinates components but must not bypass trusted execution policy.

## 5.6 Context Engine

Owns selection and packaging of model context.

It does not authorize actions.

## 5.7 Model Gateway

Owns model/provider communication and provider-specific normalization.

It does not mutate repositories.

## 5.8 Planner

Produces declarative plans and proposals.

It cannot mutate or directly execute commands.

## 5.9 Authorization

Produces durable authorization decisions.

It is deterministic and policy-driven where possible.

## 5.10 Trusted Execution Engine

Reuse the current V1.10 mutation authority.

Owns:

- artifact validation handoff
- path validation
- checkpointing
- controlled mutation
- rollback
- allowed command execution
- verification handoff

## 5.11 Diagnostics

Owns:

- failure normalization
- FailureSignature generation
- RetryLedger decisions
- escalation metadata

---

# 6. ENGINEERING RUN — CORE DATA MODEL

EngineeringRun is the central durable primitive.

Minimum conceptual entities:

- Task
- EngineeringRun
- RunStep
- Attempt
- Artifact
- ContextSnapshot
- AuthorizationDecision
- Checkpoint
- FailureSignature
- RetryLedgerEntry
- Worker
- Provider
- ModelInvocation
- VerificationResult
- MemoryRecord
- Event
- Notification

EngineeringRun should retain:

- run_id
- task_id
- repository identity
- base commit
- workspace/worktree identity
- current state
- plan identity
- attempt counters
- timestamps
- outcome

Each attempt should retain:

- attempt_id
- run_id
- step_id
- provider
- model
- context_snapshot_id
- artifact_id
- token estimates/usage when available
- start/end timestamps
- result
- failure_signature_id

Large artifacts should live on the filesystem/object layer with hashes stored in SQLite.

---

# 7. DURABLE EVENT MODEL

Use an append-only event ledger.

Initial implementation may use SQLite tables and/or append-only JSONL where appropriate, but the logical event model must be independent of presentation.

Minimum event fields:

- event_id
- timestamp
- task_id
- run_id
- step_id
- attempt_id
- actor
- event_type
- previous_state
- new_state
- artifact_hash
- context_hash
- workspace_fingerprint
- provider
- model
- token usage
- duration
- validation result
- failure signature
- reason

Events must be sufficient to answer:

- What did ASTRA do?
- Why?
- What changed?
- What model/provider was used?
- What tests ran?
- What failed?
- What was rolled back?
- Why did ASTRA stop?

---

# 8. TASK STATE MACHINE

Required logical states:

RECEIVED
QUEUED
CLAIMED
OBSERVING
CONTEXT_READY
PLANNING
PROPOSAL_READY
ARTIFACT_VALIDATED
AUTHORIZED
CHECKPOINTED
APPLYING
VERIFYING
CLASSIFYING
SIGNATURE_CREATED
RETRY_DECISION
FINALIZING
SUCCEEDED
FAILED
ABORTED_SECURITY
CANCELLED
PAUSED
WAITING_FOR_HUMAN
RECOVERY_REQUIRED

Every transition must record an event.

Pause/resume and cancellation must be durable state transitions, not ad-hoc process signals alone.

---

# 9. STRUCTURED ARTIFACT CONTRACT

Introduce a single declarative artifact envelope at the intelligence/trust boundary.

Suggested shape:

ArtifactBundle
- schema_version
- run_id
- plan_id
- intent
- file_changes[]
- command_requests[]
- verification_plan
- expected_preconditions
- risk
- artifact_hash

FileChange:

- path
- operation
- content/diff
- expected_pre_hash

CommandRequest:

- logical_command_id
- allow_list_id
- arguments
- expected_exit_codes
- reason

Raw unrestricted command strings must not be treated as authorized execution instructions.

Artifact hash must cover the canonical serialized representation.

---

# 10. TRUSTED EXECUTION API

Create a stable library-level API around the existing execution authority.

Target flow:

ArtifactBundle
→ schema validation
→ workspace precondition verification
→ authorization verification
→ checkpoint
→ controlled apply
→ verification
→ rollback on failure

The API must be callable by:

- CLI
- autonomous worker
- Telegram/API-driven control path
- tests

without requiring interactive clipboard/TTY behavior.

The trusted library API must reuse existing V1.10 safety primitives rather than reimplement them in new automation layers.

---

# 11. WORKSPACE PRECONDITIONS

Before any mutation, verify at minimum:

- expected repository identity
- expected base commit/tree state where applicable
- workspace fingerprint
- expected file hashes
- tracked/untracked constraints
- authorization validity
- worktree identity

After checkpoint and immediately before mutation, re-check critical preconditions to detect races.

A stale precondition must hard-stop the mutation.

---

# 12. WORKTREE MANAGER

Create a generic Workspace/Sandbox abstraction with a Git worktree implementation first.

Target lifecycle:

base repository
→ create task worktree
→ execute task inside worktree
→ verify
→ commit candidate
→ merge/apply according to policy
or
→ rollback/destroy worktree

The user's active worktree must not be the default unattended mutation target.

Suggested fields:

- workspace_id
- repository_path
- base_commit
- worktree_path
- branch_name
- status
- created_at
- cleanup_status

Do not make containerization mandatory on day one. Define the interface so rootless Podman/Docker/remote isolation can be added later.

---

# 13. FAILURE CLASSIFIER

Create explicit failure domains.

Infrastructure:

- worker crash
- provider timeout
- network failure
- process timeout
- resource exhaustion
- sandbox failure

Diagnostic:

- syntax error
- compile error
- import failure
- test failure
- lint/type failure
- behavioral regression

Security:

- unauthorized command
- path violation
- credential access
- network-policy violation
- artifact policy violation
- workspace trust violation

Security failures are not ordinary retryable coding failures.

---

# 14. FAILURE SIGNATURE

Canonical failure identity should be deterministic.

Suggested canonical input:

- failure domain
- category
- validator/command identity
- test identity where available
- target symbol/file
- normalized diagnostic
- relevant environment fingerprint

Hash the canonical representation with SHA-256.

Do not rely on raw stderr equality.

---

# 15. RETRYLEDGER

RetryLedgerEntry must record:

- run_id
- failure_signature
- occurrence_count
- first_seen
- last_seen
- previous strategy
- previous provider/model
- previous context_hash
- previous artifact_hash
- decision

Retry policy:

1. new failure → bounded diagnostic retry
2. repeated failure → novelty required
3. no meaningful novelty → do not repeat
4. repeated equivalent failure → escalation
5. exhausted budget → human escalation/abort
6. security failure → immediate abort

Meaningful novelty may be:

- different diagnosis
- different context
- different artifact
- different strategy
- different model/provider
- changed workspace evidence

---

# 16. CONTEXT ENGINE

Primary objective:

> minimum sufficient engineering context

Never default to sending the entire repository.

### Context levels

Level 0:
- task
- run state
- current step

Level 1:
- repository map
- relevant files
- symbol skeletons
- direct dependencies

Level 2:
- exact source ranges
- diff
- failing tests
- traceback
- verified memory

Level 3:
- deep repository expansion on demand

### Selection priority

1. task target
2. failing test/diagnostic
3. directly dependent code
4. relevant tests
5. recent changes
6. project conventions
7. verified memory
8. broad repository evidence

Every ContextSnapshot must store:

- context_snapshot_id
- context_hash
- source items
- selection policy/version
- token estimate
- compression state

---

# 17. REPOSITORY INDEX / REPOMAP

Implement a lightweight deterministic code index.

For Python initially, use AST or Tree-sitter as appropriate.

Index:

- files
- classes
- functions
- imports
- references
- tests
- CLI commands
- configuration points
- recent changes

The index must support relevance queries such as:

- what defines this symbol?
- what imports it?
- which tests exercise it?
- what changed nearby?

Do not introduce a vector database as a prerequisite.

---

# 18. MODEL GATEWAY

Create an ASTRA-native provider-neutral interface.

ModelGateway responsibilities:

- request normalization
- response normalization
- provider selection interface
- token usage capture
- timeout handling
- provider health
- model capability metadata
- cooldown handling

Adapters:

- LocalAdapter
- GeminiAdapter
- GroqAdapter
- OpenRouterAdapter
- HeavyComputeAdapter

Providers must be replaceable.

---

# 19. ZERO-COST ROUTING

Target operating model:

Tier 0 — local inference
Tier 1 — legitimate free cloud providers
Tier 2 — heavy remote inference

Current intended providers include:

- local quantized model
- Google AI Studio
- Groq
- OpenRouter free models
- Kaggle GPU for rare heavy escalation

Do not design around duplicate-account creation.

The router must understand:

- task complexity
- context size
- local RAM/CPU availability
- provider health
- rate limits/quota
- latency budget
- failure history
- token budget

When all suitable providers are unavailable:

persist task
→ PAUSED / WAITING_FOR_HUMAN
→ notify owner

Do not lose the engineering run.

---

# 20. LOCAL COMPUTE POLICY

Target hardware:

- Intel i5-1235U
- ~8 GB RAM
- Intel integrated graphics
- Omarchy/Arch

Local inference must be resource-aware.

Default policy:

- one active inference worker
- small/quantized model
- memory threshold before model launch
- timeout
- graceful fallback to remote provider

Possible backends:

- llama.cpp preferred low-level backend
- Ollama optional convenience adapter

The exact model size must be selected by benchmark on the live machine rather than hard-coded from theory.

---

# 21. TOOL REGISTRY

Build a small ASTRA-native typed tool registry.

Initial tool families:

read
search
inspect
edit
verify
vcs
diagnose

Every tool definition should include:

- tool_id
- schema_version
- input schema
- output schema
- capability class
- authorization requirements
- allowed runtime
- deterministic/side-effect classification

The registry is for controlled tool access, not unrestricted shell exposure.

MCP may later bridge external tools, but ASTRA must work without MCP.

---

# 22. AGENT LOOP

Required bounded loop:

OBSERVE
→ SELECT CONTEXT
→ MODEL
→ PROPOSE
→ VALIDATE ARTIFACT
→ AUTHORIZE
→ CHECKPOINT
→ APPLY
→ VERIFY
→ RESULT

Failure path:

RESULT
→ CLASSIFY
→ SIGNATURE
→ RetryLedger
→ RETRY / ROUTE / HUMAN / ABORT

The model cannot decide its own authorization, retry forever, or disable security policy.

---

# 23. DURABLE QUEUE

Start with SQLite.

Queue requirements:

- task_id
- run_id
- priority
- state
- worker_id
- lease_id
- lease_expiry
- heartbeat
- infrastructure_attempt_count
- created_at
- updated_at

Worker lease rules:

- claim atomically
- heartbeat regularly
- lease expires on worker loss
- expired lease becomes recoverable

Do not let two workers own the same active run unless explicitly supported for a future role.

---

# 24. DAEMON

Run ASTRA under systemd on the always-on machine.

Initial architecture:

systemd
→ ASTRA daemon
→ SQLite
→ queue
→ one worker

Daemon requirements:

- clean startup/recovery
- graceful shutdown
- durable state before exit
- heartbeats
- bounded background activity
- log/event visibility
- no silent worker loss

---

# 25. TELEGRAM CONTROL PLANE

Telegram should be a first-class control interface because the core use case is monitoring from class/hostel.

Recommended architecture:

Dedicated ASTRA Telegram bot
→ ASTRA Control API
→ durable task/run state
→ worker

Your existing Telegram userbot can optionally expose an ASTRA plugin/bridge:

existing userbot
→ ASTRA API

Do not make ASTRA runtime depend on the existing userbot.

Initial commands:

/task
/status
/runs
/pause
/resume
/cancel
/approve
/reject
/retry
/diff
/logs
/why

Remote commands become durable control/state transitions.

Example:

/cancel
→ CANCEL_REQUESTED
→ worker observes
→ safe stop
→ CANCELLED

Do not let Telegram commands directly modify repository files.

---

# 26. ENGINEERING MEMORY 2.0

Memory is structured engineering experience.

Categories:

FACT
DISCOVERY
DECISION
FAILURE_KNOWLEDGE
LESSON

Minimum provenance:

- memory_id
- repository
- commit
- run_id
- source_event
- evidence_hash
- verification_status
- created_at
- conflict state

Memory may inform context/planning.

Memory never grants execution permission.

---

# 27. CONTEXT VAULT COMPATIBILITY

Every Engineering Run should eventually be exportable as a portable checkpoint.

Checkpoint fields:

- project
- repository
- branch/worktree
- base/current commit
- task
- current state
- plan
- attempt history
- failures
- retry history
- tests
- artifacts
- context references
- memory references
- security state
- next action

The checkpoint must distinguish deterministic state from AI-generated explanation.

This preserves continuity when an AI session disappears.

---

# 28. OBSERVABILITY

Operator-facing run status must expose:

- task
- state
- worker
- worktree
- step progress
- model/provider
- retries
- latest failure
- latest test result
- token usage
- elapsed time
- next action

Example CLI target:

astra run-status <run_id>

Telegram should present a compact version of the same information.

Do not maintain separate competing status models for CLI and Telegram.

---

# 29. RESOURCE GOVERNANCE

Each Engineering Run requires budgets:

- max wall-clock
- max diagnostic retries
- max model calls
- max tokens
- max tool calls
- max changed files
- max commands
- max memory
- max CPU
- max number of context expansions

Each provider requires configurable:

- request budget
- token budget
- cooldown
- failure threshold
- rate-limit handling

The router must stop using a provider when its budget/health policy says so.

---

# 30. SCALABILITY

Principle:

> distributed-ready, distributed-optional

### Personal mode

- one daemon
- one worker
- one active worktree
- SQLite

### Stronger machine

- multiple workers
- multiple worktrees
- shared durable queue

### Multi-machine

Control plane:

- database
- queue
- scheduler

Workers:

- independent process
- leased runs
- isolated worktrees

Workers communicate via durable state/events, not fragile direct memory exchange.

Do not introduce Kubernetes, Kafka, Redis, or microservices until a measured requirement justifies them.

---

# 31. SECURITY MODEL

Trust hierarchy:

HUMAN
→ ASTRA POLICY
→ AUTHORIZATION
→ TRUSTED ENGINE
→ WORKSPACE
→ MODEL PROPOSAL

Required defenses:

- no unrestricted shell from model
- strict path validation
- structured command arguments
- mutation-time precondition checks
- worktree isolation
- credential isolation
- network restrictions
- resource budgets
- audit events
- fail-closed behavior

Protected surfaces:

- security policy
- execution authority
- authorization logic
- rollback logic
- isolation backend
- evaluator/test gate
- task state authority
- provider credentials

Changes to these areas require stronger review than normal feature code.

---

# 32. SELF-REPAIR

Self-repair is a normal Engineering Run applied to ASTRA or another repository, but with stricter policy.

Required path:

confirmed reproducible failure
→ regression test
→ isolated worktree
→ candidate patch
→ targeted verification
→ full verification
→ adversarial/security verification
→ independent review
→ approval
→ merge

Self-repair must not edit the evaluator and then trust the modified evaluator as sole proof.

---

# 33. SELF-IMPROVEMENT

ASTRA can later analyze:

- repeated failure patterns
- context inefficiency
- provider inefficiency
- slow tools
- expensive inference
- poor success rates

and propose improvements.

Candidate changes must be evaluated against a protected baseline.

---

# 34. SELF-MODIFICATION

This is a late research milestone only.

The system must never become:

ASTRA changes its authority rules
→ ASTRA evaluates changed authority rules using itself
→ ASTRA declares itself safe

Protected changes require independent evaluation and explicit human authority.

---

# 35. EXTERNAL TECHNOLOGY DECISIONS

## Hermes

ADAPT concepts:

- agent loop
- tool registry
- persistent state
- context compression
- provider abstraction
- background gateway
- memory
- interrupt/resume

Do not import Hermes as ASTRA's runtime.

## OpenHands

ADAPT:

- event-driven execution
- agent/runtime separation
- workspace abstraction
- isolation
- typed events

Do not adopt OpenHands as ASTRA's execution core.

## SWE-agent

ADAPT:

- Agent-Computer Interface
- bounded repository tools
- concise tool outputs
- syntax/feedback-oriented workflow

## Aider

ADAPT:

- RepoMap
- Git-aware workflows
- efficient context selection
- architect/editor separation

## LangChain

REJECT as core dependency by default.
Use only if a measured implementation need justifies an adapter.

## LangGraph

ADAPT concepts selectively.
Do not create a second competing Engineering Run/state system.

## MCP

KEEP as an optional interoperability boundary.
Do not require MCP internally.

## LiteLLM

ADAPT provider normalization ideas.
Optional adapter only.
ASTRA remains responsible for routing decisions.

## llama.cpp

KEEP as a preferred local inference backend candidate.

## Ollama

OPTIONAL convenience backend.

---

# 36. DEVELOPMENT MILESTONES

Milestone 0 — Forensic Cleanup

Deliverables:

- module classification
- duplicate/dead-code decisions
- architecture discrepancy list
- baseline test/integration scorecard

Milestone 1 — Real Test Depth

Deliverables:

- real temporary Git repositories
- subprocess CLI coverage
- controller/orchestrator/cycle integration
- resume/restart scenarios
- stale workspace scenarios
- untracked-file contamination scenarios

Milestone 2 — Confirmed Bug/State Hardening

Deliverables:

- reproductions
- regression tests
- minimal fixes

Specific live-repo verification targets already identified:

- broad git --output allowlist behavior
- save_state state-preservation behavior
- mutation-time path checks
- resume fingerprint correctness
- replan authorization

Milestone 3 — Trusted Artifact Boundary

Deliverables:

- ArtifactBundle
- trusted library API
- file preconditions
- command request schema
- authorization decision model

Milestone 4 — Worktree Isolation

Deliverables:

- WorktreeManager
- workspace lifecycle
- cleanup
- merge/commit policy
- crash cleanup tests

Milestone 5 — Failure Intelligence

Deliverables:

- FailureClassifier
- canonical FailureSignature
- RetryLedger
- novelty-aware retry policy

Milestone 6 — Context Engine

Deliverables:

- repository index
- RepoMap
- context selection
- ContextSnapshot
- token estimation/budgeting
- progressive expansion

Milestone 7 — Model Gateway

Deliverables:

- ModelGateway interface
- local adapter
- Gemini adapter
- Groq adapter
- OpenRouter adapter
- heavy-compute adapter interface
- provider health/quota model

Milestone 8 — Agent Runtime

Deliverables:

- Tool Registry
- Tool Contracts
- bounded agent loop
- working memory
- observation cycle
- cost/resource enforcement

Milestone 9 — Durable Async System

Deliverables:

- Task Store
- Engineering Run store
- queue
- leases
- worker heartbeat
- crash recovery
- resume

Milestone 10 — Daemon + Telegram/API

Deliverables:

- systemd daemon
- ASTRA Control API
- dedicated Telegram bot
- pause/resume/cancel/approve/status controls
- remote notifications

Milestone 11 — Observability + Memory 2.0

Deliverables:

- append-only event stream
- run status views
- provenance-aware memory
- token/cost analytics

Milestone 12 — Real Autonomous Coding

Only now enable unattended model-driven engineering as a production capability.

Milestone 13 — Multi-worker Scaling

Validate:

- concurrent worktrees
- lease correctness
- resource scheduling
- provider concurrency
- failure isolation

Milestone 14 — Controlled Self-Repair

Milestone 15 — Controlled Self-Improvement

Milestone 16 — Self-Modification Research

---

# 37. MILESTONE ACCEPTANCE GATE

A milestone is not complete because a unit-test count increased.

A milestone is complete only when applicable:

- focused tests pass
- full suite passes
- real integration tests pass
- real repository E2E passes
- adversarial tests pass
- compile/static checks pass
- security invariants pass
- diff is inspected
- documentation/checkpoint updated
- isolated Git commit exists
- rollback path remains available

---

# 38. MINIMUM REAL E2E SUITE

Build a dedicated suite using temporary Git repositories.

Required scenarios:

1. task submission
2. queue persistence
3. worker claim
4. successful single-step mutation
5. multi-step real mutation
6. test failure
7. rollback after failure
8. process crash during run
9. restart/resume
10. stale workspace on resume
11. untracked file contamination
12. malformed artifact
13. unauthorized command
14. path traversal attempt
15. provider timeout
16. repeated equivalent failure
17. escalation
18. cancellation
19. human approval
20. successful final commit
21. worker lease expiry
22. corrupted state handling
23. concurrent worker contention
24. resource budget exhaustion
25. Telegram control transition

The suite must execute real boundaries rather than mocking away the system under test.

---

# 39. PERFORMANCE / COST TESTING

Track at minimum:

- task completion time
- model calls per task
- input/output token usage
- context size
- context expansion count
- failure/retry count
- provider switches
- local inference latency
- queue wait time
- worker utilization
- memory usage

The objective is not maximum model usage.

The objective is maximum verified engineering output per unit of compute/token/time.

---

# 40. OPERATOR EXPERIENCE

One command and one remote view should be excellent.

CLI:

astra run-status <run_id>
astra run-log <run_id>
astra run-diff <run_id>
astra run-control <run_id> ...

Telegram should show the same canonical run state.

The owner should be able to understand a run without inspecting source code.

---

# 41. FIRST IMPLEMENTATION SESSION FOR CLAUDE CODE

Claude Code should NOT start by implementing model inference.

First session:

1. inspect live V1.10
2. verify branch/HEAD/clean tree
3. inspect architecture and call graph
4. classify modules
5. establish test baseline
6. reproduce already-reported live-repo bug candidates
7. write forensic/architecture artifacts
8. stop

Second session onward begins with the first approved implementation milestone only.

---

# 42. FINAL IMPLEMENTATION RULE

Never implement multiple major milestones in one uncontrolled change.

Recommended pattern:

one milestone
→ implementation
→ verification
→ commit
→ checkpoint
→ review
→ next milestone

Parallel work is allowed only for genuinely independent tasks on isolated branches/worktrees.

---

# 43. FINAL ASTRA TARGET

```text
USER
  ↓
TASK INGESTION
  ↓
DURABLE TASK
  ↓
QUEUE
  ↓
WORKER
  ↓
ENGINEERING RUN
  ↓
OBSERVE
  ↓
CONTEXT ENGINE
  ↓
MODEL GATEWAY
  ↓
PLAN / PROPOSAL
  ↓
ARTIFACT VALIDATION
  ↓
AUTHORIZATION
  ↓
WORKTREE / SANDBOX
  ↓
CHECKPOINT
  ↓
TRUSTED EXECUTION
  ↓
VERIFICATION
  ↓
SUCCESS ─────────────→ COMMIT
  │
  └→ FAILURE
       ↓
   CLASSIFY
       ↓
   SIGNATURE
       ↓
   RETRYLEDGER
      ├── retry
      ├── reroute
      ├── escalate
      ├── human
      └── abort
       ↓
   EVENTS + MEMORY
       ↓
   REPORT
       ↓
   HUMAN
```

The finished system should make this experience reliable:

```text
START TASK
    ↓
LEAVE HOSTEL / GO TO CLASS
    ↓
ASTRA CONTINUES
    ↓
CHECK PHONE
    ↓
MONITOR / CONTROL
    ↓
RETURN HOME
    ↓
REVIEW VERIFIED RESULT
```

The defining product invariant is:

> The AI session may disappear. The Engineering Run must not.

