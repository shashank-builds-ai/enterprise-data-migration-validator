# Enterprise Data Migration Validator

Validates a customer data extract **before cutover**: schema mapping with
type coercion, required/type/range/enum/format checks, referential
integrity, duplicate-entity candidates, a transparent cutover-readiness
gate, and an ordered repair + rollback plan. Pure Python standard library,
zero runtime dependencies.

This is the unglamorous work that decides whether an enterprise onboarding
lands or rolls back at 2 a.m. As a Forward Deployed Engineer you inherit a
spreadsheet-era export — currency strings, `Y/N` flags, three date formats
in one column, foreign keys pointing at accounts that were never migrated,
and the same customer entered four times — and someone asks: *"Are we ready
to cut over on Friday?"* This tool answers with evidence instead of vibes.

## What it does

- **Schema mapping + coercion** — declarative source→target field specs
  (`string/int/float/bool/date/email/phone`). Messy-but-valid values coerce
  (`"$1,234.50"` → `1234.5`, `"03/15/2024"` → `"2024-03-15"`,
  `"+1 (415) 555-0132"` → `"4155550132"`); anything ambiguous fails loudly
  as a typed issue, never a guess.
- **Row validation** — missing required, type errors, out-of-range,
  invalid enum, invalid format, broken references against parent-record
  sets, duplicate primary keys, and unmapped source fields. Each issue is
  **blocking** (stops cutover) or a **warning** (waivable with sign-off) —
  e.g. a malformed email warns, a broken foreign key blocks.
- **Duplicate / entity-resolution candidates** — blocking on normalised
  email/phone/name keys, then scoring pairs with token Jaccard + a
  from-scratch Levenshtein ratio, clustered with union-find for human
  review. It never auto-merges customer records. Name-only matches face a
  higher bar, so "Acme Logistics 12" vs "Acme Logistics 123" are not
  flagged as the same customer.
- **Cutover readiness score + gate** — a transparent penalty model
  (blocking rows dominate; warnings and duplicate clusters drag gently).
  Gate: zero blocking issues **and** score ≥ 90.
- **Repair + rollback plan** — ordered fix steps grouped by issue type
  (blocking first, largest blast radius first), each with affected rows and
  guidance an FDE can hand to the customer's data owner, plus cutover
  triggers and rollback steps (freeze writes, restore snapshot, replay
  change log, quarantine the failed batch).

## Architecture

```mermaid
flowchart LR
    A[Source extract<br/>rows + mapping JSON] --> B[Coercion<br/>per field spec]
    B --> C[Row validation<br/>required/type/range/enum/<br/>format/references/PK]
    C --> D[Duplicate detection<br/>blocking + similarity<br/>+ union-find clusters]
    D --> E[Readiness score<br/>+ cutover gate]
    E --> F[Repair plan<br/>ordered, by severity]
    E --> G[Rollback plan<br/>triggers + steps]
    H[Seeded synthetic extract<br/>known injected defects] --> I[Evaluation<br/>precision/recall by type]
```

## Measured results (synthetic data)

> **Honest data note:** evaluation data is *generated* by `synthetic.py` —
> messy-but-valid customer rows with defects injected one per defective row
> and recorded as ground truth. No real customer data. Rule-based checks
> (missing required, type, enum, range, reference, duplicate PK, unknown
> field) are deterministic, so their perfect scores say "the rules fire
> exactly when they should on this generator", not "real data is this
> clean". The genuinely heuristic part is duplicate detection, and its
> imperfect recall is the interesting number.

10 synthetic datasets × 200 rows, 18% defect rate, 343 injected defects
(`migration-validator evaluate`):

| Metric | Result |
|---|---|
| Overall precision | 1.000 |
| Overall recall | 0.974 |
| Overall F1 | 0.987 |
| Duplicate-entity precision | 1.000 |
| Duplicate-entity recall | **0.786** (33/42) |
| Rule-based defect types (8 of 9) | precision = recall = 1.000 |
| Readiness-gate accuracy (20 labelled scenarios) | 1.000 |

The missed duplicates are the deliberately hard injections: typo'd company
name with a *new* email and phone, where only fuzzy name similarity can
catch them. That is the precision/recall knob (`duplicate_threshold`) a
customer team tunes with their data owner — lower it and reviewers get
more candidates, including false ones.

Sample input (`examples/sample_input.json`, 25 synthetic rows): 5 blocking
issues (2 invalid enum, 1 broken reference, 1 missing required,
1 out-of-range), readiness 86.0, gate **fails**, repair steps ordered
`map_enum_values → load_parent_records → backfill_required →
review_out_of_range → revalidate`.

## Quickstart

```bash
pip install -e ".[dev]"
migration-validator demo                          # synthetic messy extract
migration-validator evaluate                      # precision/recall by type
migration-validator validate examples/sample_input.json
migration-validator validate input.json --fail-if-not-ready   # CI gate, exit 1
pytest                                            # 90 tests
```

Python API:

```python
from migration_validator import customer_mapping, validate_rows, generate_repair_plan

report = validate_rows(rows, customer_mapping(), {"accounts": account_ids})
print(report.summary())            # blocking vs warning, readiness, gate
print(report.duplicate_clusters)   # review groups, never auto-merged
plan = generate_repair_plan(report)
```

Input JSON for `validate` is
`{"mapping": {...}, "rows": [...], "reference_sets": {...}}` — see
`examples/sample_input.json`. Mappings are plain data, so each customer
entity (customers, orders, assets…) is a new mapping, not new code.

## Run snapshots & regression gate

Migrations re-run: the customer fixes defects, re-extracts, and the
question becomes "what got fixed, what is new, did anything regress?"
`snapshot_report` freezes a validation run into a small
JSON-serialisable snapshot — issue identity is row + field + code,
plus the readiness summary, and **no row payloads**, so snapshots are
safe to commit next to a runbook. `diff_snapshots` splits two runs
into new / resolved / persisting issues with a verdict: any *new
blocking* issue (or a readiness drop) is `regressed`, even if other
issues were fixed — a fresh cutover blocker is never hidden by
progress elsewhere. `compare` exits 1 on regression, so CI can gate a
re-extract exactly like the cutover gate.

```bash
migration-validator validate examples/sample_input.json \
    --snapshot-out run-1.json --snapshot-label "first extract"
# ... customer fixes defects, new extract arrives ...
migration-validator validate new_extract.json --snapshot-out run-2.json
migration-validator compare run-1.json run-2.json          # exit 1 if regressed
migration-validator compare run-1.json run-2.json --format csv  # new-issue worklist
```

```python
from migration_validator import diff_snapshots, snapshot_report
diff = diff_snapshots(snapshot_report(before_report),
                      snapshot_report(after_report))
print(diff.verdict, diff.readiness_delta, len(diff.new_blocking))
```

## Design choices

- **Blocking vs warning is a business decision, encoded once.** Severity
  defaults live in one table (`DEFAULT_SEVERITY`) so a steering meeting can
  reclassify an issue type in one place.
- **Transformed rows are always returned**, with `None` where a value
  could not be produced, so the customer team can diff exactly what would
  land in the target system.
- **Duplicate detection flags the later row only** — the earlier record is
  the presumed survivor — which keeps issue counts honest and gives the
  reviewer a concrete merge direction.
- **Readiness formula is deliberately simple and defensible** in a room:
  `100 − 70·blocking_row_rate − 20·warning_row_rate − 10·duplicate_row_rate`.
  No black box between the FDE and the go/no-go call.
- **Unknown source fields warn instead of vanishing.** Silently dropping a
  customer's column is how migrations lose trust; the repair plan forces an
  explicit map/archive/drop decision.

## Layout

```
src/migration_validator/
  models.py      FieldSpec / SchemaMapping / Issue / ValidationReport
  coercion.py    type-coercion rules + name/key normalisation
  validator.py   row validation, readiness gate, repair/rollback plans
  dedupe.py      blocking, Levenshtein/Jaccard similarity, clustering
  synthetic.py   seeded messy extract + injected-defect ground truth
  evaluation.py  precision/recall by defect type, readiness accuracy
  snapshot.py    run snapshots + regression-gate diff (new/resolved/persisting)
  cli.py         migration-validator demo|evaluate|validate|compare (JSON/CSV)
tests/           90 tests: coercion/models, validator, dedupe/synthetic/CLI, snapshot diff
examples/        sample_input.json
```

## License

MIT — see [LICENSE](LICENSE).
