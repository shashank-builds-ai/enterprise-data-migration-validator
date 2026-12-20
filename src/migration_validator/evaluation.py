"""Evaluation against injected ground-truth defects (synthetic data)."""

from __future__ import annotations

from collections import defaultdict
from typing import Sequence

from .synthetic import generate_dataset, generate_readiness_scenario
from .validator import validate_rows


def evaluate(seeds: Sequence[int] = range(10), n_rows: int = 200,
             defect_rate: float = 0.18) -> dict:
    """Defect-detection precision/recall by type + readiness accuracy."""
    tp: dict[str, int] = defaultdict(int)
    fp: dict[str, int] = defaultdict(int)
    fn: dict[str, int] = defaultdict(int)

    for seed in seeds:
        dataset = generate_dataset(seed=seed, n_rows=n_rows, defect_rate=defect_rate)
        report = validate_rows(dataset.rows, dataset.mapping, dataset.reference_sets)
        detected = {(i.row_id, i.code.value) for i in report.issues}
        for item in detected & dataset.ground_truth:
            tp[item[1]] += 1
        for item in detected - dataset.ground_truth:
            fp[item[1]] += 1
        for item in dataset.ground_truth - detected:
            fn[item[1]] += 1

    codes = sorted(set(tp) | set(fp) | set(fn))
    by_type: dict[str, dict] = {}
    for code in codes:
        precision = tp[code] / (tp[code] + fp[code]) if tp[code] + fp[code] else 1.0
        recall = tp[code] / (tp[code] + fn[code]) if tp[code] + fn[code] else 1.0
        by_type[code] = {
            "true_positives": tp[code], "false_positives": fp[code],
            "false_negatives": fn[code],
            "precision": round(precision, 4), "recall": round(recall, 4),
        }
    total_tp, total_fp, total_fn = sum(tp.values()), sum(fp.values()), sum(fn.values())
    micro_p = total_tp / (total_tp + total_fp) if total_tp + total_fp else 1.0
    micro_r = total_tp / (total_tp + total_fn) if total_tp + total_fn else 1.0
    micro_f1 = (2 * micro_p * micro_r / (micro_p + micro_r)
                if micro_p + micro_r else 0.0)

    # Readiness gate accuracy on labelled clean vs defective scenarios.
    correct = total = 0
    for seed in seeds:
        for ready in (True, False):
            scenario = generate_readiness_scenario(seed=seed, ready=ready,
                                                   n_rows=n_rows)
            report = validate_rows(scenario.rows, scenario.mapping,
                                   scenario.reference_sets)
            correct += int(report.ready_for_cutover is ready)
            total += 1

    return {
        "synthetic": True,
        "datasets": len(list(seeds)),
        "rows_per_dataset": n_rows,
        "defect_rate": defect_rate,
        "defects_injected": total_tp + total_fn,
        "overall": {
            "precision": round(micro_p, 4), "recall": round(micro_r, 4),
            "f1": round(micro_f1, 4),
            "true_positives": total_tp, "false_positives": total_fp,
            "false_negatives": total_fn,
        },
        "by_defect_type": by_type,
        "readiness_accuracy": round(correct / total, 4) if total else 0.0,
        "readiness_scenarios": total,
    }
