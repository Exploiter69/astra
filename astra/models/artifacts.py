from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    UNKNOWN = "unknown"


@dataclass
class FileChange:
    path: str
    operation: str = "modify"
    content: str | None = None


@dataclass
class CommandAction:
    command: str
    shell: str = "auto"
    risk: RiskLevel = RiskLevel.UNKNOWN


@dataclass
class Artifact:
    kind: str
    confidence: float
    raw_text: str
    files: list = field(default_factory=list)
    commands: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


@dataclass
class ActionPlan:
    action_id: str
    files: list = field(default_factory=list)
    commands: list = field(default_factory=list)
    risk: RiskLevel = RiskLevel.UNKNOWN
    stale: bool = False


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
