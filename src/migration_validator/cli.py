"""CLI: ``migration-validator demo|evaluate|validate`` (JSON output)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .evaluation import evaluate
from .models import SchemaMapping
from .synthetic import generate_dataset
from .validator import generate_repair_plan, validate_rows


def _emit(payload: dict) -> None:
    print(json.dumps(payload, indent=2))


def _cmd_demo(args: argparse.Namespace) -> int:
    dataset = generate_dataset(seed=args.seed, n_rows=args.rows,
                               defect_rate=args.defect_rate)
    report = validate_rows(dataset.rows, dataset.mapping, dataset.reference_sets)
    _emit({
        "synthetic": True,
        "seed": args.seed,
        "note": "Generated messy customer extract -- not real customer data.",
        "report": report.to_dict(max_issues=args.max_issues),
        "repair_plan": generate_repair_plan(report),
    })
    return 0


def _cmd_evaluate(args: argparse.Namespace) -> int:
    _emit(evaluate(seeds=range(args.datasets), n_rows=args.rows,
                   defect_rate=args.defect_rate))
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    mapping = SchemaMapping.from_dict(data["mapping"])
    report = validate_rows(data["rows"], mapping, data.get("reference_sets", {}))
    payload = {
        "synthetic": bool(data.get("synthetic", False)),
        "report": report.to_dict(include_rows=args.include_rows,
                                 max_issues=args.max_issues),
        "repair_plan": generate_repair_plan(report),
    }
    _emit(payload)
    return 0 if report.ready_for_cutover or not args.fail_if_not_ready else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="migration-validator",
        description="Enterprise data-migration validation and cutover gating.")
    sub = parser.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="validate a synthetic messy extract")
    demo.add_argument("--seed", type=int, default=7)
    demo.add_argument("--rows", type=int, default=200)
    demo.add_argument("--defect-rate", type=float, default=0.18)
    demo.add_argument("--max-issues", type=int, default=25)
    demo.set_defaults(func=_cmd_demo)

    ev = sub.add_parser("evaluate", help="precision/recall vs injected defects")
    ev.add_argument("--datasets", type=int, default=10)
    ev.add_argument("--rows", type=int, default=200)
    ev.add_argument("--defect-rate", type=float, default=0.18)
    ev.set_defaults(func=_cmd_evaluate)

    val = sub.add_parser("validate", help="validate rows from a JSON input file")
    val.add_argument("input", help="JSON with 'mapping', 'rows', 'reference_sets'")
    val.add_argument("--include-rows", action="store_true")
    val.add_argument("--max-issues", type=int, default=None)
    val.add_argument("--fail-if-not-ready", action="store_true",
                     help="exit 1 when the cutover gate fails (for CI)")
    val.set_defaults(func=_cmd_validate)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
