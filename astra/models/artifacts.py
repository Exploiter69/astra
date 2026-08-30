from __future__ import annotations

from dataclasses import dataclass, field


# ---------------------------------------------------------------------------
# Detector artifact compatibility models.
# These preserve the 3.5 detector API while the rest of Astra migrates.
# ---------------------------------------------------------------------------

@dataclass
class FileArtifact:
    path: str
    content: str
    operation: str = "modify"
    source: str = "unknown"


@dataclass
class CommandArtifact:
    command: str
    shell: str = "unknown"
    risk: str = "unknown"
    source: str = "unknown"


@dataclass
class DetectedArtifact:
    kind: str
    confidence: float
    files: list[FileArtifact] = field(default_factory=list)
    commands: list[CommandArtifact] = field(default_factory=list)
    prose: str = ""
    raw_text: str = ""
    warnings: list[str] = field(default_factory=list)
