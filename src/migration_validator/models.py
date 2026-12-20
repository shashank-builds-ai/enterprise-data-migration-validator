"""Domain models: schema mapping, validation issues, readiness report."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Sequence

FIELD_TYPES = ("string", "int", "float", "bool", "date", "email", "phone")


class Severity(Enum):
    BLOCKING = "blocking"
    WARNING = "warning"


class IssueCode(Enum):
    MISSING_REQUIRED = "missing_required"
    TYPE_ERROR = "type_error"
    OUT_OF_RANGE = "out_of_range"
    INVALID_ENUM = "invalid_enum"
    INVALID_FORMAT = "invalid_format"
    BROKEN_REFERENCE = "broken_reference"
    DUPLICATE_PK = "duplicate_primary_key"
    DUPLICATE_ENTITY = "duplicate_entity"
    UNKNOWN_FIELD = "unknown_field"


# Default severity per issue code.  Blocking issues stop cutover; warnings
# are cleaned up or explicitly waived by the customer team.
DEFAULT_SEVERITY: dict[IssueCode, Severity] = {
    IssueCode.MISSING_REQUIRED: Severity.BLOCKING,
    IssueCode.TYPE_ERROR: Severity.BLOCKING,
    IssueCode.OUT_OF_RANGE: Severity.BLOCKING,
    IssueCode.INVALID_ENUM: Severity.BLOCKING,
    IssueCode.INVALID_FORMAT: Severity.WARNING,
    IssueCode.BROKEN_REFERENCE: Severity.BLOCKING,
    IssueCode.DUPLICATE_PK: Severity.BLOCKING,
    IssueCode.DUPLICATE_ENTITY: Severity.WARNING,
    IssueCode.UNKNOWN_FIELD: Severity.WARNING,
}


@dataclass(frozen=True)
class FieldSpec:
    """One source->target field mapping with its validation rules."""

    source: str
    target: str
    type: str = "string"
    required: bool = False
    enum: tuple[str, ...] = ()
    min_value: float | None = None
    max_value: float | None = None
    pattern: str | None = None
    references: str | None = None  # name of a reference set, e.g. "accounts"
    default: Any = None

    def __post_init__(self) -> None:
        if self.type not in FIELD_TYPES:
            raise ValueError(f"field {self.source!r}: unknown type {self.type!r}")
        if (self.min_value is not None and self.max_value is not None
                and self.min_value > self.max_value):
            raise ValueError(f"field {self.source!r}: min_value exceeds max_value")
        if self.pattern is not None:
            re.compile(self.pattern)  # fail fast on a bad regex
        object.__setattr__(self, "enum", tuple(self.enum))

    def to_dict(self) -> dict[str, Any]:
        return {"source": self.source, "target": self.target, "type": self.type,
                "required": self.required, "enum": list(self.enum),
                "min_value": self.min_value, "max_value": self.max_value,
                "pattern": self.pattern, "references": self.references,
                "default": self.default}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "FieldSpec":
        return cls(source=str(data["source"]), target=str(data["target"]),
                   type=str(data.get("type", "string")),
                   required=bool(data.get("required", False)),
                   enum=tuple(data.get("enum", ())),
                   min_value=data.get("min_value"), max_value=data.get("max_value"),
                   pattern=data.get("pattern"), references=data.get("references"),
                   default=data.get("default"))


@dataclass(frozen=True)
class SchemaMapping:
    entity: str
    fields: tuple[FieldSpec, ...]
    primary_key: str  # target field name

    def __post_init__(self) -> None:
        object.__setattr__(self, "fields", tuple(self.fields))
        if not self.fields:
            raise ValueError("mapping must contain at least one field")
        targets = [f.target for f in self.fields]
        if len(set(targets)) != len(targets):
            raise ValueError("duplicate target field in mapping")
        sources = [f.source for f in self.fields]
        if len(set(sources)) != len(sources):
            raise ValueError("duplicate source field in mapping")
        if self.primary_key not in targets:
            raise ValueError(f"primary_key {self.primary_key!r} is not a target field")

    @property
    def source_fields(self) -> set[str]:
        return {f.source for f in self.fields}

    def field_for_target(self, target: str) -> FieldSpec | None:
        for spec in self.fields:
            if spec.target == target:
                return spec
        return None

    def to_dict(self) -> dict[str, Any]:
        return {"entity": self.entity, "primary_key": self.primary_key,
                "fields": [f.to_dict() for f in self.fields]}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SchemaMapping":
        return cls(entity=str(data["entity"]),
                   fields=tuple(FieldSpec.from_dict(f) for f in data["fields"]),
                   primary_key=str(data["primary_key"]))


@dataclass
class Issue:
    row_id: str
    field: str | None
    code: IssueCode
    message: str
    severity: Severity | None = None
    value: Any = None

    def __post_init__(self) -> None:
        if self.severity is None:
            self.severity = DEFAULT_SEVERITY[self.code]

    @property
    def blocking(self) -> bool:
        return self.severity is Severity.BLOCKING

    def to_dict(self) -> dict[str, Any]:
        return {"row_id": self.row_id, "field": self.field,
                "code": self.code.value, "severity": self.severity.value,
                "message": self.message, "value": self.value}


@dataclass
class DuplicateCandidate:
    row_a: str
    row_b: str
    score: float
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"row_a": self.row_a, "row_b": self.row_b,
                "score": round(self.score, 4), "reasons": list(self.reasons)}


@dataclass
class ValidationReport:
    entity: str
    total_rows: int
    transformed_rows: list[dict[str, Any]]
    issues: list[Issue]
    duplicate_candidates: list[DuplicateCandidate] = field(default_factory=list)
    duplicate_clusters: list[list[str]] = field(default_factory=list)

    @property
    def blocking_issues(self) -> list[Issue]:
        return [i for i in self.issues if i.blocking]

    @property
    def warning_issues(self) -> list[Issue]:
        return [i for i in self.issues if not i.blocking]

    @property
    def rows_with_blocking(self) -> set[str]:
        return {i.row_id for i in self.blocking_issues}

    @property
    def clean_row_rate(self) -> float:
        if not self.total_rows:
            return 1.0
        dirty = {i.row_id for i in self.issues}
        return 1.0 - len(dirty) / self.total_rows

    def issues_by_code(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for issue in self.issues:
            counts[issue.code.value] = counts.get(issue.code.value, 0) + 1
        return dict(sorted(counts.items()))

    @property
    def readiness_score(self) -> float:
        """0-100 cutover readiness.

        Transparent penalty model an FDE can defend in a steering meeting:
        blocking rows dominate, warnings and unresolved duplicate clusters
        drag the score down more gently.
        """
        if not self.total_rows:
            return 100.0
        blocking_rate = len(self.rows_with_blocking) / self.total_rows
        warning_rows = {i.row_id for i in self.warning_issues}
        warning_rate = len(warning_rows) / self.total_rows
        dup_rows = {row for cluster in self.duplicate_clusters for row in cluster}
        dup_rate = len(dup_rows) / self.total_rows
        score = 100.0 - 70.0 * blocking_rate - 20.0 * warning_rate - 10.0 * dup_rate
        return round(max(0.0, min(100.0, score)), 2)

    @property
    def ready_for_cutover(self) -> bool:
        """Gate: no blocking issues at all and score at/above 90."""
        return not self.blocking_issues and self.readiness_score >= 90.0

    def summary(self) -> dict[str, Any]:
        return {
            "entity": self.entity,
            "total_rows": self.total_rows,
            "blocking_issues": len(self.blocking_issues),
            "warning_issues": len(self.warning_issues),
            "rows_with_blocking": len(self.rows_with_blocking),
            "clean_row_rate": round(self.clean_row_rate, 4),
            "issues_by_code": self.issues_by_code(),
            "duplicate_candidates": len(self.duplicate_candidates),
            "duplicate_clusters": len(self.duplicate_clusters),
            "readiness_score": self.readiness_score,
            "ready_for_cutover": self.ready_for_cutover,
        }

    def to_dict(self, include_rows: bool = False, max_issues: int | None = None) -> dict[str, Any]:
        issues = self.issues if max_issues is None else self.issues[:max_issues]
        payload: dict[str, Any] = {
            "summary": self.summary(),
            "issues": [i.to_dict() for i in issues],
            "duplicate_candidates": [d.to_dict() for d in self.duplicate_candidates],
            "duplicate_clusters": self.duplicate_clusters,
        }
        if include_rows:
            payload["transformed_rows"] = self.transformed_rows
        return payload
