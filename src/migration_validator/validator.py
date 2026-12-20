"""Row validation, cutover gating and repair/rollback plan generation."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Mapping, Sequence

from .coercion import CoercionError, coerce_value, is_missing
from .dedupe import cluster_duplicates, find_duplicate_candidates
from .models import Issue, IssueCode, SchemaMapping, ValidationReport


def validate_rows(
    rows: Sequence[Mapping[str, Any]],
    mapping: SchemaMapping,
    reference_sets: Mapping[str, Sequence[Any]] | None = None,
    *,
    name_field: str = "name",
    email_field: str = "email",
    phone_field: str = "phone",
    duplicate_threshold: float = 0.82,
    detect_duplicates: bool = True,
) -> ValidationReport:
    """Map + validate source rows against the target schema.

    Checks, in order: unknown source fields, required presence, type
    coercion, enum membership, numeric range, regex format, referential
    integrity against ``reference_sets``, duplicate primary keys, and
    near-duplicate entities.  Transformed rows are always returned (with
    ``None`` where a value could not be produced) so a customer team can
    diff exactly what would land in the target system.
    """
    references = {name: {str(v) for v in values}
                  for name, values in (reference_sets or {}).items()}
    issues: list[Issue] = []
    transformed: list[dict[str, Any]] = []
    pk_source = next(f.source for f in mapping.fields
                     if f.target == mapping.primary_key)

    for index, row in enumerate(rows):
        raw_pk = row.get(pk_source)
        row_id = str(raw_pk) if not is_missing(raw_pk) else f"row-{index + 1}"
        for key in row:
            if key not in mapping.source_fields:
                issues.append(Issue(row_id, key, IssueCode.UNKNOWN_FIELD,
                                    f"source field {key!r} has no mapping",
                                    value=row[key]))
        out: dict[str, Any] = {}
        for spec in mapping.fields:
            raw = row.get(spec.source)
            if is_missing(raw):
                if spec.default is not None:
                    out[spec.target] = spec.default
                else:
                    out[spec.target] = None
                    if spec.required:
                        issues.append(Issue(
                            row_id, spec.target, IssueCode.MISSING_REQUIRED,
                            f"required field {spec.target!r} is missing/blank",
                            value=raw))
                continue
            try:
                value = coerce_value(raw, spec)
            except CoercionError as exc:
                # A malformed email is a format warning (the record can still
                # migrate; outreach just cannot use it); other type failures
                # would corrupt the target and therefore block.
                code = (IssueCode.INVALID_FORMAT if spec.type == "email"
                        else IssueCode.TYPE_ERROR)
                issues.append(Issue(row_id, spec.target, code, str(exc), value=raw))
                out[spec.target] = None
                continue
            out[spec.target] = value
            if spec.enum and str(value) not in spec.enum:
                issues.append(Issue(
                    row_id, spec.target, IssueCode.INVALID_ENUM,
                    f"{value!r} not in allowed values {list(spec.enum)}", value=value))
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if spec.min_value is not None and value < spec.min_value:
                    issues.append(Issue(
                        row_id, spec.target, IssueCode.OUT_OF_RANGE,
                        f"{value} below minimum {spec.min_value}", value=value))
                if spec.max_value is not None and value > spec.max_value:
                    issues.append(Issue(
                        row_id, spec.target, IssueCode.OUT_OF_RANGE,
                        f"{value} above maximum {spec.max_value}", value=value))
            if spec.pattern and not re.search(spec.pattern, str(value)):
                issues.append(Issue(
                    row_id, spec.target, IssueCode.INVALID_FORMAT,
                    f"{value!r} does not match pattern {spec.pattern!r}", value=value))
            if spec.references:
                known = references.get(spec.references)
                if known is None:
                    raise ValueError(
                        f"field {spec.target!r} references unknown set "
                        f"{spec.references!r}; pass it via reference_sets")
                if str(value) not in known:
                    issues.append(Issue(
                        row_id, spec.target, IssueCode.BROKEN_REFERENCE,
                        f"{value!r} not found in reference set {spec.references!r}",
                        value=value))
        transformed.append(out)

    # Duplicate primary keys: flag every occurrence after the first.
    seen: set[str] = set()
    for out in transformed:
        pk = out.get(mapping.primary_key)
        if pk is None:
            continue
        if str(pk) in seen:
            issues.append(Issue(str(pk), mapping.primary_key,
                                IssueCode.DUPLICATE_PK,
                                f"primary key {pk!r} appears more than once",
                                value=pk))
        seen.add(str(pk))

    candidates = []
    clusters: list[list[str]] = []
    if detect_duplicates:
        candidates = find_duplicate_candidates(
            transformed, mapping.primary_key, name_field=name_field,
            email_field=email_field, phone_field=phone_field,
            threshold=duplicate_threshold)
        clusters = cluster_duplicates(candidates)
        for cand in candidates:
            # Flag the later row only: the earlier record is the presumed
            # survivor, which keeps issue counts (and evaluation) honest.
            issues.append(Issue(
                cand.row_b, name_field, IssueCode.DUPLICATE_ENTITY,
                f"possible duplicate of {cand.row_a} "
                f"(score {cand.score:.2f}: {', '.join(cand.reasons)})"))

    return ValidationReport(entity=mapping.entity, total_rows=len(rows),
                            transformed_rows=transformed, issues=issues,
                            duplicate_candidates=candidates,
                            duplicate_clusters=clusters)


# --------------------------------------------------------------------------
# Repair + rollback planning
# --------------------------------------------------------------------------

_REPAIR_ACTIONS: dict[IssueCode, tuple[str, str]] = {
    IssueCode.MISSING_REQUIRED: (
        "backfill_required",
        "Backfill required values from the source system of record, or "
        "quarantine the row out of the cutover batch."),
    IssueCode.TYPE_ERROR: (
        "fix_type_errors",
        "Correct un-coercible values at source (or extend the coercion rule "
        "with customer sign-off) and re-extract."),
    IssueCode.OUT_OF_RANGE: (
        "review_out_of_range",
        "Confirm with the business owner whether out-of-range values are "
        "data errors or a sign the target constraint is wrong."),
    IssueCode.INVALID_ENUM: (
        "map_enum_values",
        "Add explicit source->target enum mappings for unmapped values; "
        "never silently bucket them into 'other'."),
    IssueCode.BROKEN_REFERENCE: (
        "load_parent_records",
        "Load or create the missing parent records first, or repoint the "
        "foreign key; re-run referential checks before cutover."),
    IssueCode.DUPLICATE_PK: (
        "resolve_duplicate_keys",
        "Keep one surviving record per primary key and merge child "
        "references onto it before loading."),
    IssueCode.DUPLICATE_ENTITY: (
        "review_duplicate_entities",
        "Customer data owner reviews each duplicate cluster and picks the "
        "survivor; the tool does not auto-merge."),
    IssueCode.INVALID_FORMAT: (
        "clean_formats",
        "Clean malformed emails/formats or accept them as known warnings "
        "with a signed waiver."),
    IssueCode.UNKNOWN_FIELD: (
        "decide_unmapped_fields",
        "Decide per unmapped source field: map it, archive it, or drop it "
        "with written customer approval."),
}


def generate_repair_plan(report: ValidationReport) -> dict[str, Any]:
    """Ordered repair steps plus a rollback plan for cutover day."""
    by_code: dict[IssueCode, list[Issue]] = defaultdict(list)
    for issue in report.issues:
        by_code[issue.code].append(issue)

    steps: list[dict[str, Any]] = []
    # Blocking repairs first, largest blast radius first within a severity.
    ordered = sorted(by_code.items(),
                     key=lambda kv: (not kv[1][0].blocking, -len(kv[1]), kv[0].value))
    for number, (code, code_issues) in enumerate(ordered, start=1):
        action, guidance = _REPAIR_ACTIONS[code]
        steps.append({
            "step": number,
            "action": action,
            "issue_code": code.value,
            "severity": code_issues[0].severity.value,
            "issue_count": len(code_issues),
            "affected_rows": sorted({i.row_id for i in code_issues})[:50],
            "guidance": guidance,
        })
    steps.append({
        "step": len(steps) + 1,
        "action": "revalidate",
        "issue_code": None,
        "severity": "blocking",
        "issue_count": 0,
        "affected_rows": [],
        "guidance": "Re-run validation on the repaired extract; cutover gate "
                    "requires zero blocking issues and readiness >= 90.",
    })

    counts = Counter(i.code.value for i in report.issues)
    return {
        "entity": report.entity,
        "readiness_score": report.readiness_score,
        "ready_for_cutover": report.ready_for_cutover,
        "issue_counts": dict(sorted(counts.items())),
        "repair_steps": steps,
        "cutover_gate": {
            "blocking_issues_must_be": 0,
            "minimum_readiness_score": 90,
            "current_blocking_issues": len(report.blocking_issues),
            "current_readiness_score": report.readiness_score,
            "passes": report.ready_for_cutover,
        },
        "rollback_plan": {
            "triggers": [
                "blocking validation failures in the post-load smoke checks",
                "row-count or checksum mismatch between source extract and target",
                "customer acceptance tests failing on migrated records",
            ],
            "steps": [
                "Freeze writes on the target entity and announce rollback in "
                "the cutover channel.",
                "Restore the pre-cutover snapshot of the target tables taken "
                "immediately before load.",
                "Replay any writes captured during the cutover window from "
                "the change log onto the restored snapshot.",
                "Re-point integrations to the source system and verify with "
                "the same smoke checks that triggered rollback.",
                "Keep the failed batch quarantined (never delete it) for "
                "root-cause analysis before the next attempt.",
            ],
        },
    }
