"""Run-to-run snapshots and a regression gate for validation reports.

A migration is rarely validated once: the customer fixes a batch of
defects, re-extracts, and the FDE re-runs.  The question in the
steering meeting is never "how many issues?" in isolation -- it is
"what got fixed, what is new since last run, and did anything
regress?".  This module freezes a :class:`ValidationReport` into a
small JSON-serialisable snapshot (issue identity = row + field + code,
plus the readiness summary) and diffs two snapshots into new /
resolved / persisting issues with a plain verdict.  Snapshots contain
no row payloads, so they are safe to commit next to a migration
runbook and diff in CI; ``regressed`` can fail a pipeline exactly like
the cutover gate does.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import Any, Mapping

from .models import ValidationReport

SNAPSHOT_VERSION = 1


def _issue_key(issue: Mapping[str, Any]) -> tuple[str, str, str]:
    return (str(issue["row_id"]), str(issue.get("field") or ""),
            str(issue["code"]))


def snapshot_report(report: ValidationReport, label: str = "") -> dict[str, Any]:
    """Freeze a report into a JSON-serialisable snapshot (no row data)."""
    issues = [
        {"row_id": i.row_id, "field": i.field, "code": i.code.value,
         "severity": i.severity.value if i.severity else None,
         "message": i.message}
        for i in report.issues
    ]
    issues.sort(key=_issue_key)
    return {
        "snapshot_version": SNAPSHOT_VERSION,
        "label": label,
        "entity": report.entity,
        "summary": report.summary(),
        "issues": issues,
        "duplicate_clusters": sorted(sorted(c)
                                      for c in report.duplicate_clusters),
    }


@dataclass(frozen=True)
class SnapshotDiff:
    entity: str
    new_issues: tuple[dict[str, Any], ...]
    resolved_issues: tuple[dict[str, Any], ...]
    persisting_issues: tuple[dict[str, Any], ...]
    readiness_before: float
    readiness_after: float
    blocking_before: int
    blocking_after: int
    verdict: str  # "regressed" | "improved" | "unchanged"

    @property
    def readiness_delta(self) -> float:
        return round(self.readiness_after - self.readiness_before, 2)

    @property
    def new_blocking(self) -> tuple[dict[str, Any], ...]:
        return tuple(i for i in self.new_issues
                     if i.get("severity") == "blocking")

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity": self.entity,
            "verdict": self.verdict,
            "readiness_before": self.readiness_before,
            "readiness_after": self.readiness_after,
            "readiness_delta": self.readiness_delta,
            "blocking_before": self.blocking_before,
            "blocking_after": self.blocking_after,
            "new_issues": list(self.new_issues),
            "new_blocking_issues": list(self.new_blocking),
            "resolved_issues": list(self.resolved_issues),
            "persisting_issues": list(self.persisting_issues),
            "counts": {
                "new": len(self.new_issues),
                "resolved": len(self.resolved_issues),
                "persisting": len(self.persisting_issues),
            },
        }

    def new_issues_csv(self) -> str:
        """CSV worklist of just the newly-appeared issues (for the fix queue)."""
        buffer = io.StringIO()
        writer = csv.DictWriter(
            buffer, fieldnames=["row_id", "field", "code", "severity", "message"])
        writer.writeheader()
        for issue in self.new_issues:
            writer.writerow({k: issue.get(k) or "" for k in writer.fieldnames})
        return buffer.getvalue()


def _check_snapshot(snap: Mapping[str, Any], name: str) -> None:
    if not isinstance(snap, Mapping):
        raise ValueError(f"{name} snapshot must be a mapping")
    if snap.get("snapshot_version") != SNAPSHOT_VERSION:
        raise ValueError(
            f"{name} snapshot_version must be {SNAPSHOT_VERSION}, "
            f"got {snap.get('snapshot_version')!r}")
    for key in ("entity", "summary", "issues"):
        if key not in snap:
            raise ValueError(f"{name} snapshot is missing {key!r}")
    for issue in snap["issues"]:
        if not isinstance(issue, Mapping) or "row_id" not in issue \
                or "code" not in issue:
            raise ValueError(f"{name} snapshot has a malformed issue: {issue!r}")


def diff_snapshots(before: Mapping[str, Any],
                   after: Mapping[str, Any]) -> SnapshotDiff:
    """Diff two snapshots of the same entity.

    Verdict rules, in order: any *new blocking* issue (or a readiness
    drop) is ``regressed`` even if other issues were fixed -- a fresh
    cutover blocker is never hidden by progress elsewhere.  Otherwise
    resolved issues or a readiness gain is ``improved``; identical
    issue sets are ``unchanged``.
    """
    _check_snapshot(before, "before")
    _check_snapshot(after, "after")
    if before["entity"] != after["entity"]:
        raise ValueError(
            f"cannot diff snapshots of different entities: "
            f"{before['entity']!r} vs {after['entity']!r}")
    before_by_key = {_issue_key(i): dict(i) for i in before["issues"]}
    after_by_key = {_issue_key(i): dict(i) for i in after["issues"]}
    new = tuple(after_by_key[k] for k in sorted(after_by_key.keys()
                                                - before_by_key.keys()))
    resolved = tuple(before_by_key[k] for k in sorted(before_by_key.keys()
                                                      - after_by_key.keys()))
    persisting = tuple(after_by_key[k] for k in sorted(after_by_key.keys()
                                                       & before_by_key.keys()))
    readiness_before = float(before["summary"]["readiness_score"])
    readiness_after = float(after["summary"]["readiness_score"])
    blocking_before = int(before["summary"]["blocking_issues"])
    blocking_after = int(after["summary"]["blocking_issues"])
    new_blocking = any(i.get("severity") == "blocking" for i in new)
    if new_blocking or readiness_after < readiness_before:
        verdict = "regressed"
    elif resolved or readiness_after > readiness_before:
        verdict = "improved"
    else:
        verdict = "unchanged"
    return SnapshotDiff(
        entity=str(after["entity"]), new_issues=new, resolved_issues=resolved,
        persisting_issues=persisting, readiness_before=readiness_before,
        readiness_after=readiness_after, blocking_before=blocking_before,
        blocking_after=blocking_after, verdict=verdict)
