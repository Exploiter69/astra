
"""Deterministic engineering memory manager built on ASTRA StorageManager."""

from __future__ import annotations

import hashlib
import time
from typing import Any, Optional

from .models import (
    MemoryCategory,
    MemoryFilter,
    MemoryRecord,
    VerificationStatus,
)


def generate_record_id(
    category: MemoryCategory,
    title: str,
    statement: str,
) -> str:
    raw = f"{category.value}:{title.strip()}:{statement.strip()}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    slug = "_".join(title.strip().lower().split())[:32].strip("_")
    return f"{category.value}_{slug}_{digest}"


class EngineeringMemoryEngine:
    """Persistent engineering-memory facade over ASTRA StorageManager."""

    def __init__(self, storage: Any):
        required = ("load_memory_records", "save_memory_records")
        missing = [name for name in required if not hasattr(storage, name)]
        if missing:
            raise TypeError(
                "StorageManager memory contract missing: " + ", ".join(missing)
            )
        self.storage = storage

    @staticmethod
    def _timestamp() -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def add_record(
        self,
        category: MemoryCategory,
        title: str,
        statement: str,
        evidence: str,
        path: Optional[str] = None,
        version: str = "v1.3.0-rc1",
        tags: tuple[str, ...] = (),
        metadata: Optional[dict[str, Any]] = None,
        timestamp: Optional[str] = None,
    ) -> MemoryRecord:
        """Create an UNVERIFIED record.

        Verification is deliberately a separate operation.
        """
        record = MemoryRecord(
            record_id=generate_record_id(category, title, statement),
            category=category,
            title=title.strip(),
            statement=statement.strip(),
            evidence=evidence.strip(),
            path=path.strip() if path else None,
            status=VerificationStatus.UNVERIFIED,
            timestamp=(timestamp or self._timestamp()).strip(),
            version=version.strip(),
            tags=tuple(tag.strip() for tag in tags if tag.strip()),
            metadata=metadata or {},
        )

        records = self.storage.load_memory_records()
        existing = next(
            (idx for idx, item in enumerate(records)
             if item.record_id == record.record_id),
            None,
        )

        if existing is None:
            records.append(record)
        else:
            records[existing] = record

        if not self.storage.save_memory_records(records):
            raise RuntimeError("ASTRA engineering memory persistence failed")

        return record

    def verify_record(
        self,
        record_id: str,
        verifier: str = "human_review",
        verification_evidence: Optional[str] = None,
    ) -> Optional[MemoryRecord]:
        """Explicitly elevate one record to VERIFIED."""
        records = self.storage.load_memory_records()

        for idx, record in enumerate(records):
            if record.record_id != record_id:
                continue

            metadata = dict(record.metadata)
            metadata["verified_by"] = verifier
            metadata["verified_at"] = self._timestamp()

            if verification_evidence:
                metadata["verification_evidence"] = verification_evidence

            updated = MemoryRecord(
                record_id=record.record_id,
                category=record.category,
                title=record.title,
                statement=record.statement,
                evidence=record.evidence,
                path=record.path,
                status=VerificationStatus.VERIFIED,
                timestamp=record.timestamp,
                version=record.version,
                tags=record.tags,
                metadata=metadata,
            )

            records[idx] = updated

            if not self.storage.save_memory_records(records):
                raise RuntimeError("ASTRA engineering memory persistence failed")

            return updated

        return None

    def get_record(self, record_id: str) -> Optional[MemoryRecord]:
        return next(
            (
                record
                for record in self.storage.load_memory_records()
                if record.record_id == record_id
            ),
            None,
        )

    def list_records(
        self,
        filter_criteria: Optional[MemoryFilter] = None,
    ) -> list[MemoryRecord]:
        records = self.storage.load_memory_records()

        if filter_criteria is None:
            return records

        result: list[MemoryRecord] = []
        for record in records:
            if (
                filter_criteria.verified_only
                and not record.is_verified
            ):
                continue

            if (
                filter_criteria.category is not None
                and record.category != filter_criteria.category
            ):
                continue

            if (
                filter_criteria.version is not None
                and record.version != filter_criteria.version
            ):
                continue

            if (
                filter_criteria.tag is not None
                and filter_criteria.tag not in record.tags
            ):
                continue

            if filter_criteria.path is not None:
                wanted = filter_criteria.path.rstrip("/")
                actual = (record.path or "").rstrip("/")
                if actual != wanted and not actual.startswith(wanted + "/"):
                    continue

            result.append(record)

        return result

    def retrieve_records(
        self,
        filter_criteria: Optional[MemoryFilter] = None,
    ) -> list[MemoryRecord]:
        """Future engineering context retrieval: VERIFIED by default."""
        criteria = filter_criteria or MemoryFilter(verified_only=True)
        if not criteria.verified_only:
            criteria = MemoryFilter(
                category=criteria.category,
                path=criteria.path,
                tag=criteria.tag,
                version=criteria.version,
                verified_only=True,
            )
        return self.list_records(criteria)

    def record_failure_lesson(
        self,
        failure_statement: str,
        correction_statement: str,
        lesson_statement: str,
        evidence: str,
        path: Optional[str] = None,
        version: str = "v1.3.0-rc1",
    ) -> tuple[MemoryRecord, MemoryRecord, MemoryRecord]:
        """Create FAILURE -> CORRECTION -> LESSON, all initially UNVERIFIED."""

        location = path or "General Engineering"

        failure = self.add_record(
            category=MemoryCategory.FAILURE,
            title=f"Failure in {location}",
            statement=failure_statement,
            evidence=evidence,
            path=path,
            version=version,
            tags=("diagnostic", "failure"),
        )

        correction = self.add_record(
            category=MemoryCategory.CORRECTION,
            title=f"Correction for {location}",
            statement=correction_statement,
            evidence=(
                f"Correction derived from failure {failure.record_id}: "
                f"{evidence}"
            ),
            path=path,
            version=version,
            tags=("correction", "fix"),
            metadata={"source_failure_id": failure.record_id},
        )

        lesson = self.add_record(
            category=MemoryCategory.LESSON,
            title=f"Lesson: {location}",
            statement=lesson_statement,
            evidence=(
                f"Lesson derived from correction {correction.record_id}"
            ),
            path=path,
            version=version,
            tags=("lesson", "rule"),
            metadata={
                "source_failure_id": failure.record_id,
                "source_correction_id": correction.record_id,
            },
        )

        return failure, correction, lesson

    def state_summary(self) -> dict[str, Any]:
        records = self.storage.load_memory_records()

        categories: dict[str, int] = {
            category.value: 0 for category in MemoryCategory
        }
        verified = 0
        unverified = 0

        for record in records:
            categories[record.category.value] += 1
            if record.is_verified:
                verified += 1
            else:
                unverified += 1

        return {
            "total": len(records),
            "verified": verified,
            "unverified": unverified,
            "categories": categories,
        }

    def export_context(
        self,
        path: Optional[str] = None,
        version: Optional[str] = None,
        tag: Optional[str] = None,
    ) -> str:
        records = self.retrieve_records(
            MemoryFilter(
                path=path,
                version=version,
                tag=tag,
                verified_only=True,
            )
        )

        grouped: dict[MemoryCategory, list[MemoryRecord]] = {
            category: [] for category in MemoryCategory
        }

        for record in records:
            grouped[record.category].append(record)

        sections = [
            ("1. SECURITY RULES", MemoryCategory.SECURITY),
            ("2. VERIFIED INVARIANTS", MemoryCategory.INVARIANT),
            ("3. VERIFIED CONTRACTS", MemoryCategory.CONTRACT),
            ("4. ARCHITECTURAL DECISIONS", MemoryCategory.ARCHITECTURE),
            ("5. VERIFIED VERIFICATION KNOWLEDGE", MemoryCategory.VERIFICATION),
            ("6. VERIFIED CORRECTIONS", MemoryCategory.CORRECTION),
            ("7. VERIFIED ENGINEERING LESSONS", MemoryCategory.LESSON),
            ("8. KNOWN FAILURE PATTERNS", MemoryCategory.FAILURE),
        ]

        out = [
            "# ASTRA AUTHORITATIVE ENGINEERING CONTEXT",
            "",
            "Only VERIFIED engineering memory is authoritative.",
            "Memory never grants execution authority.",
            "",
        ]

        for header, category in sections:
            out.append(f"## {header}")
            out.append("")
            items = grouped[category]

            if not items:
                out.append("None recorded.")
                out.append("")
                continue

            for record in items:
                location = f" [{record.path}]" if record.path else ""
                out.append(
                    f"- **{record.title}**{location}: {record.statement}"
                )
                out.append(f"  Evidence: {record.evidence}")
                out.append(f"  Memory ID: `{record.record_id}`")
            out.append("")

        return "\n".join(out)
