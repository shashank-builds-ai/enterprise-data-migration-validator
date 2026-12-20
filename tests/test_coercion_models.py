import pytest

from migration_validator import (
    CoercionError, FieldSpec, Issue, IssueCode, SchemaMapping, Severity,
    coerce_value, is_missing, normalize_name,
)


def spec(type_, **kw):
    return FieldSpec("src", "tgt", type_, **kw)


def test_coerce_int_from_string():
    assert coerce_value("42", spec("int")) == 42


def test_coerce_int_with_thousands_separator():
    assert coerce_value("1,200", spec("int")) == 1200


def test_coerce_int_from_whole_float_string():
    assert coerce_value("42.0", spec("int")) == 42


def test_coerce_int_rejects_fraction():
    with pytest.raises(CoercionError):
        coerce_value("4.5", spec("int"))


def test_coerce_int_rejects_bool():
    with pytest.raises(CoercionError):
        coerce_value(True, spec("int"))


def test_coerce_float_currency():
    assert coerce_value("$1,234.50", spec("float")) == 1234.50


def test_coerce_float_percent():
    assert coerce_value("12.5%", spec("float")) == 12.5


def test_coerce_float_rejects_text():
    with pytest.raises(CoercionError):
        coerce_value("lots", spec("float"))


@pytest.mark.parametrize("raw", ["Y", "yes", "TRUE", "1", "on"])
def test_coerce_bool_true_variants(raw):
    assert coerce_value(raw, spec("bool")) is True


@pytest.mark.parametrize("raw", ["N", "no", "False", "0", "off"])
def test_coerce_bool_false_variants(raw):
    assert coerce_value(raw, spec("bool")) is False


def test_coerce_bool_rejects_maybe():
    with pytest.raises(CoercionError):
        coerce_value("maybe", spec("bool"))


def test_coerce_date_us_format():
    assert coerce_value("03/15/2024", spec("date")) == "2024-03-15"


def test_coerce_date_iso_passthrough():
    assert coerce_value("2024-03-15", spec("date")) == "2024-03-15"


def test_coerce_date_rejects_garbage():
    with pytest.raises(CoercionError):
        coerce_value("sometime in March", spec("date"))


def test_coerce_email_lowercases():
    assert coerce_value(" Ops@Example.COM ", spec("email")) == "ops@example.com"


def test_coerce_email_rejects_invalid():
    with pytest.raises(CoercionError):
        coerce_value("not-an-email", spec("email"))


def test_coerce_phone_strips_formatting_and_country_code():
    assert coerce_value("+1 (415) 555-0132", spec("phone")) == "4155550132"


def test_coerce_phone_rejects_short_number():
    with pytest.raises(CoercionError):
        coerce_value("555-0132", spec("phone"))


def test_coerce_string_trims():
    assert coerce_value("  Acme  ", spec("string")) == "Acme"


@pytest.mark.parametrize("raw", [None, "", "  ", "NULL", "n/a", "-"])
def test_is_missing_variants(raw):
    assert is_missing(raw)


def test_is_missing_false_for_zero():
    assert not is_missing(0) and not is_missing("0")


def test_normalize_name_strips_suffix_and_punctuation():
    assert normalize_name("Acme Logistics, Inc.") == "acme logistics"
    assert normalize_name("THE Acme LLC") == "acme"


def test_normalize_name_none_is_empty():
    assert normalize_name(None) == ""


def test_field_spec_rejects_unknown_type():
    with pytest.raises(ValueError):
        FieldSpec("a", "b", "uuid")


def test_field_spec_rejects_inverted_range():
    with pytest.raises(ValueError):
        FieldSpec("a", "b", "int", min_value=10, max_value=1)


def test_field_spec_rejects_bad_regex():
    with pytest.raises(Exception):
        FieldSpec("a", "b", "string", pattern="[unclosed")


def test_mapping_rejects_duplicate_target():
    with pytest.raises(ValueError):
        SchemaMapping("e", (FieldSpec("a", "x"), FieldSpec("b", "x")), "x")


def test_mapping_rejects_pk_not_a_target():
    with pytest.raises(ValueError):
        SchemaMapping("e", (FieldSpec("a", "x"),), "missing")


def test_mapping_dict_round_trip():
    mapping = SchemaMapping(
        "customers",
        (FieldSpec("cust_id", "customer_id", "string", required=True),
         FieldSpec("seg", "segment", "string", enum=("SMB", "ENT"))),
        "customer_id")
    assert SchemaMapping.from_dict(mapping.to_dict()) == mapping


def test_issue_default_severity_blocking_and_warning():
    blocking = Issue("R1", "f", IssueCode.MISSING_REQUIRED, "x")
    warning = Issue("R1", "f", IssueCode.UNKNOWN_FIELD, "x")
    assert blocking.severity is Severity.BLOCKING and blocking.blocking
    assert warning.severity is Severity.WARNING and not warning.blocking
