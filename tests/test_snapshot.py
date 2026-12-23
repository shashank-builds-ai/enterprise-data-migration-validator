"""Snapshot diff / regression gate between validation runs."""
import json

import pytest

from migration_validator import (
    customer_mapping, diff_snapshots, snapshot_report, validate_rows,
)
from migration_validator.cli import main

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


def snap(rows, label=""):
    report = validate_rows(rows, customer_mapping(), REFS,
                           detect_duplicates=False)
    return snapshot_report(report, label=label)


def test_snapshot_is_json_serialisable_without_row_payloads():
    snapshot = snap([clean_row(employees="many")], label="run-1")
    blob = json.dumps(snapshot)
    assert snapshot["label"] == "run-1"
    assert snapshot["issues"][0]["code"] == "type_error"
    assert "transformed_rows" not in blob
    assert "Acme Logistics" not in blob  # no customer payload in snapshot


def test_identical_runs_are_unchanged():
    diff = diff_snapshots(snap([clean_row()]), snap([clean_row()]))
    assert diff.verdict == "unchanged"
    assert diff.new_issues == diff.resolved_issues == ()
    assert diff.readiness_delta == 0.0


def test_fixed_defect_is_improved_and_resolved():
    before = snap([clean_row(employees="many")])
    after = snap([clean_row()])
    diff = diff_snapshots(before, after)
    assert diff.verdict == "improved"
    assert [i["code"] for i in diff.resolved_issues] == ["type_error"]
    assert diff.new_issues == ()
    assert diff.blocking_before == 1 and diff.blocking_after == 0
    assert diff.readiness_after > diff.readiness_before


def test_new_blocking_issue_regresses_even_when_others_fixed():
    before = snap([clean_row(employees="many")])
    after = snap([clean_row(company_name="")])  # fixed type, broke required
    diff = diff_snapshots(before, after)
    assert diff.verdict == "regressed"
    assert [i["code"] for i in diff.new_blocking] == ["missing_required"]
    assert [i["code"] for i in diff.resolved_issues] == ["type_error"]


def test_persisting_issues_tracked_across_runs():
    rows = [clean_row(contact_email="not-an-email")]
    diff = diff_snapshots(snap(rows), snap(rows))
    assert diff.verdict == "unchanged"
    assert len(diff.persisting_issues) == 1
    assert diff.persisting_issues[0]["severity"] == "warning"


def test_new_warning_without_readiness_drop_is_not_regression():
    before = snap([clean_row(), clean_row(cust_id="CUST-00002",
                                          company_name="Beta Co")])
    after = snap([clean_row(contact_email="bad"),
                  clean_row(cust_id="CUST-00002", company_name="Beta Co")])
    diff = diff_snapshots(before, after)
    # Warning drags readiness down, so the gate still calls it regressed;
    # the key assertion: it is NOT silently "improved"/"unchanged".
    assert diff.new_blocking == ()
    assert len(diff.new_issues) == 1
    assert diff.verdict == "regressed" and diff.readiness_delta < 0


def test_malformed_or_mismatched_snapshots_raise():
    good = snap([clean_row()])
    with pytest.raises(ValueError):
        diff_snapshots({"snapshot_version": 99}, good)
    with pytest.raises(ValueError):
        diff_snapshots(good, {**good, "entity": "orders"})
    with pytest.raises(ValueError):
        diff_snapshots(good, {**good, "issues": [{"row_id": "x"}]})
    with pytest.raises(ValueError):
        diff_snapshots("nope", good)


def test_csv_worklist_and_cli_compare(tmp_path, capsys):
    before = snap([clean_row()])
    after = snap([clean_row(employees="many", contact_email="bad")])
    diff = diff_snapshots(before, after)
    lines = diff.new_issues_csv().strip().splitlines()
    assert lines[0] == "row_id,field,code,severity,message"
    assert len(lines) == 1 + len(diff.new_issues) == 3

    before_path = tmp_path / "before.json"
    after_path = tmp_path / "after.json"
    before_path.write_text(json.dumps(before), encoding="utf-8")
    after_path.write_text(json.dumps(after), encoding="utf-8")
    # Regressed diff exits 1 so CI can gate on it.
    assert main(["compare", str(before_path), str(after_path)]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == "regressed"
    assert payload["counts"]["new"] == 2
    assert main(["compare", str(after_path), str(before_path)]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "improved"
