# Astra 3.5 — Modular Build

This package is the Phase 3.5 architectural refactor of Astra. The established,
tested implementation is isolated at `astra/core/legacy.py` and exposed through
explicit subsystem boundaries so future changes can replace individual modules
without destabilizing the mature workflow.

## Run

    python astra.py
    python astra.py inspect
    python astra.py plan
    python astra.py auto
    python astra.py loop
    python astra.py doctor
    python astra.py autopilot

Or:

    python -m astra

## Layout

`cli.py`, `state.py`, `workspace.py`, and `clipboard.py` are infrastructure
boundaries. `detection/`, `parsing/`, `planning/`, `execution/`, `validation/`,
`recovery/`, `automation/`, `models/`, and `plugins/` are independently
replaceable domains. `core/legacy.py` is retained as a compatibility/behavior
anchor while those boundaries are migrated incrementally.

## Important

The Gucci prompt is not included here and is not modified by this project.
