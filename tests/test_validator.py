import pytest

from migration_validator import (
    FieldSpec, IssueCode, SchemaMapping, customer_mapping,
    generate_repair_plan, validate_rows,
)

REFS = {"accounts": ["ACC-0001", "ACC-0002"]}


def clean_row(**kw):
    row = {
        "cust_id": "CUST-00001", "company_name": "Acme Logistics 1",
        "contact_email": "ops@acme.example.com", "phone": "(415) 555-0101",
        "segment": "SMB", "annual_revenue": "$1,000,000", "employees": "50",
        "is_active": "Y", "signup_date": "03/15/2024", "account_ref": "ACC-0001",
    }
    row.update(kw)
    return row


def validate(rows, **kw):
    return validate_rows(rows, customer_mapping(), REFS, **kw)


def codes(report):
    return {i.code for i in report.issues}


def test_clean_messy_row_passes_and_coerces():
    report = validate([clean_row()])
    assert report.issues == []
    out = report.transformed_rows[0]
    assert out["annual_revenue"] == 1_000_000.0
    assert out["employees"] == 50 and out["is_active"] is True
    assert out["signup_date"] == "2024-03-15"
    assert out["phone"] == "4155550101"
    assert report.ready_for_cutover and report.readiness_score == 100.0


def test_missing_required_blocks_cutover():
    report = validate([clean_row(company_name="")])
    assert IssueCode.MISSING_REQUIRED in codes(report)
    assert not report.ready_for_cutover
    assert report.transformed_rows[0]["name"] is None


def test_missing_optional_field_is_fine():
    report = validate([clean_row(contact_email="")])
    assert report.issues == []
    assert report.transformed_rows[0]["email"] is None


def test_type_error_is_blocking():
    report = validate([clean_row(employees="many")])
    issue = report.issues[0]
    assert issue.code is IssueCode.TYPE_ERROR and issue.blocking


def test_invalid_email_is_warning_not_blocking():
    report = validate([clean_row(contact_email="not-an-email")])
    issue = report.issues[0]
    assert issue.code is IssueCode.INVALID_FORMAT and not issue.blocking


def test_out_of_range_below_minimum():
    report = validate([clean_row(annual_revenue="-5")])
    assert IssueCode.OUT_OF_RANGE in codes(report)


def test_out_of_range_above_maximum():
    report = validate([clean_row(employees="2000000")])
    assert IssueCode.OUT_OF_RANGE in codes(report)


def test_invalid_enum():
    report = validate([clean_row(segment="GOV")])
    assert IssueCode.INVALID_ENUM in codes(report)


def test_broken_reference():
    report = validate([clean_row(account_ref="ACC-9999")])
    assert IssueCode.BROKEN_REFERENCE in codes(report)


def test_unknown_reference_set_raises():
    with pytest.raises(ValueError):
        validate_rows([clean_row()], customer_mapping(), {})


def test_unknown_source_field_is_warning():
    report = validate([clean_row(legacy_notes="hi")])
    issue = report.issues[0]
    assert issue.code is IssueCode.UNKNOWN_FIELD and not issue.blocking


def test_duplicate_primary_key_flags_second_occurrence():
    rows = [clean_row(), clean_row(company_name="Other Co 2",
                                    contact_email="b@other.example.com",
                                    phone="(415) 555-0102")]
    report = validate(rows)
    dup = [i for i in report.issues if i.code is IssueCode.DUPLICATE_PK]
    assert len(dup) == 1 and dup[0].row_id == "CUST-00001"


def test_default_value_applied_when_missing():
    mapping = SchemaMapping(
        "e", (FieldSpec("id", "id", "string", required=True),
              FieldSpec("status", "status", "string", default="active")), "id")
    report = validate_rows([{"id": "1"}], mapping, {})
    assert report.transformed_rows[0]["status"] == "active"
    assert report.issues == []


def test_pattern_format_check():
    mapping = SchemaMapping(
        "e", (FieldSpec("id", "id", "string", required=True),
              FieldSpec("code", "code", "string", pattern=r"^[A-Z]{3}-\d+$")), "id")
    report = validate_rows([{"id": "1", "code": "bad"}], mapping, {})
    assert IssueCode.INVALID_FORMAT in codes(report)


def test_readiness_score_drops_with_blocking_rows():
    rows = [clean_row(cust_id=f"CUST-{i:05d}", company_name=f"Co {i}",
                      contact_email=f"o{i}@x{i}.example.com",
                      phone=f"(415) 555-01{i:02d}") for i in range(1, 11)]
    rows[0]["segment"] = ""
    report = validate(rows)
    assert report.readiness_score < 100
    assert not report.ready_for_cutover


def test_empty_dataset_is_ready():
    report = validate([])
    assert report.total_rows == 0 and report.ready_for_cutover
    assert report.clean_row_rate == 1.0


def test_report_summary_shape():
    summary = validate([clean_row(segment="")]).summary()
    assert summary["blocking_issues"] == 1
    assert summary["issues_by_code"]["missing_required"] == 1
    assert summary["ready_for_cutover"] is False


def test_repair_plan_orders_blocking_first_and_has_rollback():
    report = validate([clean_row(segment="", legacy_notes="x")])
    plan = generate_repair_plan(report)
    assert plan["repair_steps"][0]["severity"] == "blocking"
    assert plan["repair_steps"][-1]["action"] == "revalidate"
    assert plan["cutover_gate"]["passes"] is False
    assert plan["rollback_plan"]["steps"] and plan["rollback_plan"]["triggers"]


def test_repair_plan_clean_report_only_revalidates():
    plan = generate_repair_plan(validate([clean_row()]))
    assert [s["action"] for s in plan["repair_steps"]] == ["revalidate"]
    assert plan["ready_for_cutover"] is True


def test_row_without_pk_gets_positional_id():
    report = validate([clean_row(cust_id="")])
    assert report.issues[0].row_id == "row-1"
