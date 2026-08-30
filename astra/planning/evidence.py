"""Repository-grounded evidence collection."""

from __future__ import annotations

import hashlib
from typing import Optional

from ..memory.manager import EngineeringMemoryEngine
from ..memory.models import MemoryCategory, MemoryFilter
from .models import EvidenceType, PlanningEvidence, RepositoryObservation, TaskGoal


def _evidence_id(source: str, statement: str) -> str:
    digest = hashlib.sha256(f"{source}:{statement}".encode()).hexdigest()[:12]
    return f"ev_{digest}"


class EvidenceCollector:
    def __init__(self, memory_engine: Optional[EngineeringMemoryEngine] = None):
        self.memory_engine = memory_engine

    def collect_evidence(self, goal: TaskGoal, observation: RepositoryObservation):
        items = []

        if observation.is_repo:
            statement = (
                f"Repository branch '{observation.branch}', "
                f"HEAD '{observation.head_commit}', "
                f"uncommitted={observation.has_uncommitted_changes}."
            )
            items.append(
                PlanningEvidence(
                    _evidence_id("git", statement),
                    "git",
                    EvidenceType.GIT_STATUS,
                    statement,
                )
            )

        candidates = observation.project_profile.get("test_candidates", [])
        if candidates:
            statement = "Approved verification candidates: " + ", ".join(map(str, candidates))
            items.append(
                PlanningEvidence(
                    _evidence_id("project_profile", statement),
                    "project_profile",
                    EvidenceType.PROJECT_PROFILE,
                    statement,
                )
            )

        if self.memory_engine:
            records = self.memory_engine.retrieve_records(
                MemoryFilter(verified_only=True)
            )
            for record in records:
                relevant = record.category in {
                    MemoryCategory.SECURITY,
                    MemoryCategory.INVARIANT,
                    MemoryCategory.CONTRACT,
                }
                if record.path and any(
                    record.path == area or record.path.startswith(area.rstrip("/") + "/")
                    for area in goal.affected_areas
                ):
                    relevant = True
                if record.path and record.path in goal.requested_files:
                    relevant = True
                if relevant:
                    statement = (
                        f"[{record.category.value.upper()}] "
                        f"{record.title}: {record.statement}"
                    )
                    items.append(
                        PlanningEvidence(
                            _evidence_id(f"memory:{record.record_id}", statement),
                            f"memory:{record.record_id}",
                            EvidenceType.VERIFIED_MEMORY,
                            statement,
                            path=record.path,
                            is_authoritative=True,
                            metadata={"memory_record_id": record.record_id},
                        )
                    )

        for path in goal.requested_files:
            if path in observation.relevant_files:
                statement = f"Repository contains requested file '{path}'."
                items.append(
                    PlanningEvidence(
                        _evidence_id(path, "exists"),
                        path,
                        EvidenceType.REPO_FILE,
                        statement,
                        path=path,
                    )
                )

        return sorted(items, key=lambda x: (x.evidence_type.value, x.evidence_id))
