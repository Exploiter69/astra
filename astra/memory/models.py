
"""Typed models for persistent ASTRA engineering memory."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Optional


class MemoryCategory(str, Enum):
    CONTRACT = "contract"
    INVARIANT = "invariant"
    FAILURE = "failure"
    CORRECTION = "correction"
    SECURITY = "security"
    ARCHITECTURE = "architecture"
    VERIFICATION = "verification"
    LESSON = "lesson"


class VerificationStatus(str, Enum):
    VERIFIED = "verified"
    UNVERIFIED = "unverified"


@dataclass(frozen=True)
class MemoryRecord:
    """Immutable engineering memory record."""

    record_id: str
    category: MemoryCategory
    title: str
    statement: str
    evidence: str
    path: Optional[str] = None
    status: VerificationStatus = VerificationStatus.UNVERIFIED
    timestamp: str = ""
    version: str = ""
    tags: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(
        default_factory=lambda: MappingProxyType({})
    )

    def __post_init__(self) -> None:
        if not self.record_id.strip():
            raise ValueError("record_id must not be empty")
        if not self.title.strip():
            raise ValueError("title must not be empty")
        if not self.statement.strip():
            raise ValueError("statement must not be empty")
        if not self.evidence.strip():
            raise ValueError("evidence must not be empty")
        if not self.timestamp.strip():
            raise ValueError("timestamp must not be empty")
        if not self.version.strip():
            raise ValueError("version must not be empty")

        object.__setattr__(self, "tags", tuple(sorted(set(self.tags))))
        object.__setattr__(
            self,
            "metadata",
            MappingProxyType(dict(self.metadata)),
        )

    @property
    def is_verified(self) -> bool:
        return self.status is VerificationStatus.VERIFIED

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "category": self.category.value,
            "title": self.title,
            "statement": self.statement,
            "evidence": self.evidence,
            "path": self.path,
            "status": self.status.value,
            "timestamp": self.timestamp,
            "version": self.version,
            "tags": list(self.tags),
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "MemoryRecord":
        if not isinstance(data, Mapping):
            raise ValueError("memory record must be a mapping")

        try:
            category = MemoryCategory(data["category"])
            status = VerificationStatus(data["status"])
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError("invalid memory category/status") from exc

        tags_raw = data.get("tags", [])
        if not isinstance(tags_raw, (list, tuple)):
            raise ValueError("tags must be a list or tuple")

        metadata_raw = data.get("metadata", {})
        if not isinstance(metadata_raw, Mapping):
            raise ValueError("metadata must be a mapping")

        path = data.get("path")
        if path is not None and not isinstance(path, str):
            raise ValueError("path must be a string or null")

        return cls(
            record_id=data.get("record_id", ""),
            category=category,
            title=data.get("title", ""),
            statement=data.get("statement", ""),
            evidence=data.get("evidence", ""),
            path=path,
            status=status,
            timestamp=data.get("timestamp", ""),
            version=data.get("version", ""),
            tags=tuple(str(x) for x in tags_raw),
            metadata=dict(metadata_raw),
        )


@dataclass(frozen=True)
class MemoryFilter:
    """Deterministic memory retrieval filter."""

    category: Optional[MemoryCategory] = None
    path: Optional[str] = None
    tag: Optional[str] = None
    version: Optional[str] = None
    verified_only: bool = True
