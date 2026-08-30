# ASTRA Architectural Decisions

## v1.1.0 Step A: Dead Abstraction Retirement & LoopDecision Adoption

**Context:**
ASTRA contained parallel, unused abstractions for artifacts and loop state. `cmd_loop_35` was assigning raw variables instead of using a structured object for loop decisions.

**Decisions:**
1. **Retired Unused Models:** `Artifact`, `ActionPlan`, `FileChange`, `CommandAction`, and `RiskLevel` from `astra/models/artifacts.py` were retired as they were unused parallel abstractions. The active compatibility models (`FileArtifact`, `CommandArtifact`, `DetectedArtifact`) were preserved exactly.
2. **Retired LoopState:** `astra/automation/state_machine.py` was deleted as its vocabulary represented a future multi-step autonomous loop and did not match the current `cmd_loop_35` single-shot flow.
3. **Adopted LoopDecision:** The existing `LoopDecision` dataclass in `astra/core/legacy.py` was wired into `cmd_loop_35`. The function now instantiates the object after branch evaluation and uses its fields for CLI output, preserving exact user-visible behavior while ensuring internal semantic structure.

**Scope Boundaries:**
This milestone is structural only. It does NOT introduce autonomous execution, self-modification, new model network routing, or execution authority changes. All existing execution boundaries and security policies remain strictly intact.
