"""Enterprise data-migration validator.

Schema mapping with type coercion, row validation (required/type/range/
enum/format/referential integrity), duplicate-entity candidates, a cutover
readiness gate, and repair/rollback plan generation.  Pure standard library.
"""

from .coercion import CoercionError, coerce_value, is_missing, normalize_name
from .dedupe import cluster_duplicates, find_duplicate_candidates, levenshtein, similarity
from .evaluation import evaluate
from .models import (
    DuplicateCandidate, FieldSpec, Issue, IssueCode, SchemaMapping, Severity,
    ValidationReport,
)
from .synthetic import (
    SyntheticDataset, customer_mapping, generate_dataset,
    generate_readiness_scenario,
)
from .validator import generate_repair_plan, validate_rows

__version__ = "0.1.0"

__all__ = [
    "CoercionError", "DuplicateCandidate", "FieldSpec", "Issue", "IssueCode",
    "SchemaMapping", "Severity", "SyntheticDataset", "ValidationReport",
    "cluster_duplicates", "coerce_value", "customer_mapping", "evaluate",
    "find_duplicate_candidates", "generate_dataset", "generate_readiness_scenario",
    "generate_repair_plan", "is_missing", "levenshtein", "normalize_name",
    "similarity", "validate_rows", "__version__",
]
