"""Seeded synthetic messy customer data with known injected defects.

SYNTHETIC DATA: companies, emails and revenues are generated, never real
customer records.  Defects are injected one per defective row and recorded
as ground truth, which is what makes precision/recall measurement possible.
Clean rows are still *messy-but-valid* (currency strings, ``Y/N`` flags,
US dates, formatted phones) so coercion is exercised on every row.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any

from .models import FieldSpec, IssueCode, SchemaMapping

DEFECT_TYPES = [
    IssueCode.MISSING_REQUIRED, IssueCode.TYPE_ERROR, IssueCode.OUT_OF_RANGE,
    IssueCode.INVALID_ENUM, IssueCode.INVALID_FORMAT,
    IssueCode.BROKEN_REFERENCE, IssueCode.DUPLICATE_PK,
    IssueCode.DUPLICATE_ENTITY, IssueCode.UNKNOWN_FIELD,
]

_ADJECTIVES = ["Northwind", "Bluepeak", "Harbor", "Summit", "Cedar", "Vertex",
               "Lakeside", "Ironwood", "Silverline", "Redwood"]
_NOUNS = ["Logistics", "Foods", "Systems", "Health", "Energy", "Retail",
          "Labs", "Freight", "Works", "Partners"]


def customer_mapping() -> SchemaMapping:
    return SchemaMapping(
        entity="customers",
        primary_key="customer_id",
        fields=(
            FieldSpec("cust_id", "customer_id", "string", required=True),
            FieldSpec("company_name", "name", "string", required=True),
            FieldSpec("contact_email", "email", "email"),
            FieldSpec("phone", "phone", "phone"),
            FieldSpec("segment", "segment", "string", required=True,
                      enum=("SMB", "MID_MARKET", "ENTERPRISE")),
            FieldSpec("annual_revenue", "annual_revenue", "float",
                      min_value=0, max_value=10_000_000_000),
            FieldSpec("employees", "employees", "int", min_value=1,
                      max_value=1_000_000),
            FieldSpec("is_active", "is_active", "bool"),
            FieldSpec("signup_date", "signup_date", "date"),
            FieldSpec("account_ref", "account_id", "string", required=True,
                      references="accounts"),
        ))


@dataclass
class SyntheticDataset:
    rows: list[dict[str, Any]]
    mapping: SchemaMapping
    reference_sets: dict[str, list[str]]
    ground_truth: set[tuple[str, str]] = field(default_factory=set)
    labelled_ready: bool | None = None
    seed: int = 0
    synthetic: bool = True


def _typo(text: str, rng: random.Random) -> str:
    letters = [i for i, ch in enumerate(text) if ch.isalpha()]
    if not letters:
        return text
    i = rng.choice(letters)
    return text[:i] + text[i + 1:]  # dropped letter, the classic CRM typo


def _clean_row(rng: random.Random, i: int, accounts: list[str]) -> dict[str, Any]:
    name = f"{rng.choice(_ADJECTIVES)} {rng.choice(_NOUNS)} {i}"
    return {
        "cust_id": f"CUST-{i:05d}",
        "company_name": name,
        "contact_email": f"Ops{i}@Example-{i}.com",
        "phone": f"(415) 555-{1000 + i:04d}",
        "segment": rng.choice(["SMB", "MID_MARKET", "ENTERPRISE"]),
        "annual_revenue": f"${rng.randint(50_000, 50_000_000):,}",
        "employees": str(rng.randint(3, 20_000)),
        "is_active": rng.choice(["Y", "N", "true", "false"]),
        "signup_date": f"{rng.randint(1, 12):02d}/{rng.randint(1, 28):02d}/"
                       f"{rng.randint(2019, 2025)}",
        "account_ref": rng.choice(accounts),
    }


def _inject(row: dict[str, Any], defect: IssueCode, rows: list[dict[str, Any]],
            index: int, rng: random.Random,
            defective: set[int] | None = None) -> str:
    """Mutate ``row`` with one defect; return the row_id it will be flagged under."""
    row_id = row["cust_id"]
    if defect is IssueCode.MISSING_REQUIRED:
        row[rng.choice(["company_name", "segment"])] = ""
    elif defect is IssueCode.TYPE_ERROR:
        row["employees"] = rng.choice(["many", "TBD-ish", "12o"])
    elif defect is IssueCode.OUT_OF_RANGE:
        row["annual_revenue"] = rng.choice(["-5000", "$-1,200"])
    elif defect is IssueCode.INVALID_ENUM:
        row["segment"] = rng.choice(["Enterprise-Plus", "SMB2", "GOV"])
    elif defect is IssueCode.INVALID_FORMAT:
        row["contact_email"] = rng.choice(["not-an-email", "missing@tld", "@x.com"])
    elif defect is IssueCode.BROKEN_REFERENCE:
        row["account_ref"] = f"ACC-9{index:04d}"
    elif defect is IssueCode.DUPLICATE_PK and index > 0:
        row["cust_id"] = rows[rng.randrange(index)]["cust_id"]
        row_id = row["cust_id"]
    elif defect is IssueCode.DUPLICATE_ENTITY and index > 0:
        # Copy from a clean row so the injected duplicate carries exactly one
        # defect (copying a defective row would smear its defect too).
        clean = [k for k in range(index) if k not in (defective or set())]
        source = rows[rng.choice(clean)] if clean else rows[0]
        mode = rng.random()
        if mode < 0.5:
            # Obvious duplicate: same contact details, legal-suffix variant.
            row["company_name"] = source["company_name"] + rng.choice([" Inc.", " LLC", ""])
            row["contact_email"] = source["contact_email"]
            row["phone"] = source["phone"]
        elif mode < 0.8:
            # Same phone, typo'd name, fresh email.
            row["company_name"] = _typo(source["company_name"], rng)
            row["phone"] = source["phone"]
        else:
            # Hardest: typo'd name only -- new email and phone.
            row["company_name"] = _typo(source["company_name"], rng)
    elif defect is IssueCode.UNKNOWN_FIELD:
        row["legacy_notes"] = "migrated from spreadsheet v3"
    return row_id


def generate_dataset(seed: int = 7, n_rows: int = 200,
                     defect_rate: float = 0.18) -> SyntheticDataset:
    if n_rows < 0 or not 0.0 <= defect_rate <= 1.0:
        raise ValueError("n_rows >= 0 and defect_rate within [0, 1] required")
    rng = random.Random(seed)
    accounts = [f"ACC-{i:04d}" for i in range(1, 61)]
    rows: list[dict[str, Any]] = []
    truth: set[tuple[str, str]] = set()
    defective: set[int] = set()
    for i in range(1, n_rows + 1):
        row = _clean_row(rng, i, accounts)
        rows.append(row)
        if i > 5 and rng.random() < defect_rate:
            defect = rng.choice(DEFECT_TYPES)
            flagged_id = _inject(row, defect, rows, len(rows) - 1, rng, defective)
            defective.add(len(rows) - 1)
            truth.add((flagged_id, defect.value))
    return SyntheticDataset(rows=rows, mapping=customer_mapping(),
                            reference_sets={"accounts": accounts},
                            ground_truth=truth, seed=seed)


def generate_readiness_scenario(seed: int, ready: bool,
                                n_rows: int = 200) -> SyntheticDataset:
    """Labelled cutover scenario: clean/warning-only vs blocking defects."""
    if ready:
        # No defects at all, or a sprinkling of warnings only.
        dataset = generate_dataset(seed=seed, n_rows=n_rows, defect_rate=0.0)
        rng = random.Random(seed + 10_000)
        for i in rng.sample(range(10, n_rows), k=min(4, n_rows // 10)):
            defect = rng.choice([IssueCode.UNKNOWN_FIELD, IssueCode.INVALID_FORMAT])
            flagged = _inject(dataset.rows[i], defect, dataset.rows, i, rng)
            dataset.ground_truth.add((flagged, defect.value))
    else:
        dataset = generate_dataset(seed=seed, n_rows=n_rows, defect_rate=0.22)
    dataset.labelled_ready = ready
    return dataset
