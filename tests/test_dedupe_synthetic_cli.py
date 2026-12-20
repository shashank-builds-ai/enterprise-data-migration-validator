import json

import pytest

from migration_validator import (
    cluster_duplicates, evaluate, find_duplicate_candidates,
    generate_dataset, generate_readiness_scenario, levenshtein, similarity,
    validate_rows,
)
from migration_validator.cli import main


def rows(*specs):
    return [{"customer_id": cid, "name": name, "email": email, "phone": phone}
            for cid, name, email, phone in specs]


def test_levenshtein_basics():
    assert levenshtein("kitten", "sitting") == 3
    assert levenshtein("", "abc") == 3
    assert levenshtein("same", "same") == 0


def test_similarity_bounds():
    assert similarity("acme logistics", "acme logistics") == 1.0
    assert similarity("", "acme") == 0.0
    assert 0.0 < similarity("acme logistics", "acme logistcs") < 1.0


def test_duplicate_same_email_detected():
    candidates = find_duplicate_candidates(rows(
        ("1", "Acme Logistics", "ops@acme.com", "4155550101"),
        ("2", "Acme Logistics Inc", "ops@acme.com", "4155559999")), "customer_id")
    assert len(candidates) == 1 and "same email" in candidates[0].reasons


def test_duplicate_same_phone_detected():
    candidates = find_duplicate_candidates(rows(
        ("1", "Acme Logistics", "a@acme.com", "4155550101"),
        ("2", "Acme Logistcs", "b@other.com", "4155550101")), "customer_id")
    assert len(candidates) == 1


def test_distinct_customers_not_flagged():
    candidates = find_duplicate_candidates(rows(
        ("1", "Acme Logistics 12", "a@acme.com", "4155550101"),
        ("2", "Acme Logistics 123", "b@acme.com", "4155550102"),
        ("3", "Harbor Foods 9", "c@harbor.com", "4155550103")), "customer_id")
    assert candidates == []


def test_missing_emails_do_not_match_each_other():
    candidates = find_duplicate_candidates(rows(
        ("1", "Acme Logistics", None, None),
        ("2", "Harbor Foods", None, None)), "customer_id")
    assert candidates == []


def test_duplicate_threshold_validated():
    with pytest.raises(ValueError):
        find_duplicate_candidates([], "customer_id", threshold=1.5)


def test_cluster_duplicates_union_find():
    candidates = find_duplicate_candidates(rows(
        ("1", "Acme Logistics", "ops@acme.com", "4155550101"),
        ("2", "Acme Logistics", "ops@acme.com", "4155550101"),
        ("3", "Acme Logistics", "ops@acme.com", "4155550101"),
        ("4", "Harbor Foods", "h@harbor.com", "4155550104")), "customer_id")
    assert cluster_duplicates(candidates) == [["1", "2", "3"]]


def test_generate_dataset_deterministic():
    a = generate_dataset(seed=3, n_rows=50)
    b = generate_dataset(seed=3, n_rows=50)
    assert a.rows == b.rows and a.ground_truth == b.ground_truth


def test_generate_dataset_labels_synthetic_and_injects_defects():
    dataset = generate_dataset(seed=3, n_rows=200, defect_rate=0.2)
    assert dataset.synthetic and len(dataset.ground_truth) > 10


def test_clean_dataset_has_no_issues():
    dataset = generate_dataset(seed=3, n_rows=100, defect_rate=0.0)
    report = validate_rows(dataset.rows, dataset.mapping, dataset.reference_sets)
    assert report.issues == [] and report.ready_for_cutover


def test_readiness_scenarios_labelled():
    ready = generate_readiness_scenario(seed=1, ready=True, n_rows=100)
    not_ready = generate_readiness_scenario(seed=1, ready=False, n_rows=100)
    assert ready.labelled_ready is True and not_ready.labelled_ready is False
    ready_report = validate_rows(ready.rows, ready.mapping, ready.reference_sets)
    blocked_report = validate_rows(not_ready.rows, not_ready.mapping,
                                   not_ready.reference_sets)
    assert ready_report.ready_for_cutover
    assert not blocked_report.ready_for_cutover


def test_evaluate_metrics_shape():
    result = evaluate(seeds=range(3), n_rows=120)
    assert result["synthetic"] is True
    assert 0.0 <= result["overall"]["precision"] <= 1.0
    assert 0.0 <= result["overall"]["recall"] <= 1.0
    assert result["readiness_accuracy"] == 1.0
    assert "duplicate_entity" in result["by_defect_type"]


def test_evaluate_rule_based_defects_are_exact():
    result = evaluate(seeds=range(3), n_rows=120)
    for code in ("missing_required", "type_error", "broken_reference"):
        if code in result["by_defect_type"]:
            assert result["by_defect_type"][code]["precision"] == 1.0
            assert result["by_defect_type"][code]["recall"] == 1.0


def test_cli_demo_json(capsys):
    assert main(["demo", "--rows", "60"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["synthetic"] is True
    assert payload["report"]["summary"]["total_rows"] == 60
    assert "repair_plan" in payload


def test_cli_evaluate_json(capsys):
    assert main(["evaluate", "--datasets", "2", "--rows", "80"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["datasets"] == 2 and "by_defect_type" in payload


def test_cli_validate_from_file(tmp_path, capsys):
    dataset = generate_dataset(seed=5, n_rows=30, defect_rate=0.0)
    payload_in = {"synthetic": True, "mapping": dataset.mapping.to_dict(),
                  "rows": dataset.rows, "reference_sets": dataset.reference_sets}
    path = tmp_path / "input.json"
    path.write_text(json.dumps(payload_in), encoding="utf-8")
    assert main(["validate", str(path), "--fail-if-not-ready"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["report"]["summary"]["ready_for_cutover"] is True


def test_cli_validate_gate_failure_exit_code(tmp_path, capsys):
    dataset = generate_dataset(seed=5, n_rows=60, defect_rate=0.4)
    payload_in = {"mapping": dataset.mapping.to_dict(), "rows": dataset.rows,
                  "reference_sets": dataset.reference_sets}
    path = tmp_path / "input.json"
    path.write_text(json.dumps(payload_in), encoding="utf-8")
    assert main(["validate", str(path), "--fail-if-not-ready"]) == 1
    capsys.readouterr()


def test_cli_validate_missing_file_errors(capsys):
    assert main(["validate", "/nonexistent/input.json"]) == 2
    assert "error" in capsys.readouterr().err
