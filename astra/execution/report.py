def print_prompt_block(message: str) -> None:
    from ..core.legacy import UI
    UI.prompt_block(message)


def print_artifact_report(artifact) -> None:
    from ..core.legacy import UI

    UI.info(
        f"Detected response: {artifact.kind} "
        f"(confidence {artifact.confidence:.0%})"
    )
    if artifact.files:
        print(f"    Files: {len(artifact.files)}")
        for f in artifact.files:
            print(f"      {f.operation:<7} {f.path}")
    if artifact.commands:
        print(f"    Commands: {len(artifact.commands)}")
        for c in artifact.commands:
            print(f"      [{c.risk.upper():8}] {c.command}")
    if artifact.warnings:
        for warning in artifact.warnings:
            UI.warn(warning)
