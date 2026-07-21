from __future__ import annotations

import pytest

from bqlooker.errors import NamingError
from bqlooker.naming import (
    dataset_id,
    normalize_label_value,
    slugify,
    validate_dataset_id,
    validate_labels,
    validate_slug,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Acme Corp", "acme_corp"),
        ("Acme Corp. — Q3 Analysis", "acme_corp_q3_analysis"),
        ("Café Data", "cafe_data"),
        ("  spaced   out  ", "spaced_out"),
        ("multiple___underscores", "multiple_underscores"),
        ("2024 Review", "e_2024_review"),
    ],
)
def test_slugify_produces_safe_identifiers(raw: str, expected: str) -> None:
    assert slugify(raw) == expected


def test_slugify_rejects_input_with_no_usable_characters() -> None:
    with pytest.raises(NamingError):
        slugify("—!!!—")


@pytest.mark.parametrize("bad", ["Acme", "9lives", "has-dash", "has space", ""])
def test_validate_slug_rejects_invalid_slugs(bad: str) -> None:
    with pytest.raises(NamingError):
        validate_slug(bad)


def test_dataset_id_composes_prefix_and_layer() -> None:
    assert dataset_id("acme", "raw") == "acme_raw"


def test_dataset_id_without_prefix_is_just_the_layer() -> None:
    assert dataset_id("", "raw") == "raw"


@pytest.mark.parametrize("bad", ["has-dash", "has space", "has.dot", ""])
def test_validate_dataset_id_rejects_characters_bigquery_forbids(bad: str) -> None:
    with pytest.raises(NamingError):
        validate_dataset_id(bad)


def test_validate_dataset_id_enforces_the_length_cap() -> None:
    with pytest.raises(NamingError, match="1024"):
        validate_dataset_id("a" * 1025)


def test_normalize_label_value_lowercases_and_replaces_illegal_characters() -> None:
    assert normalize_label_value("Acme Corp.") == "acme-corp"


def test_normalize_label_value_truncates_to_the_limit() -> None:
    assert len(normalize_label_value("x" * 100)) == 63


def test_validate_labels_rejects_a_key_that_does_not_start_with_a_letter() -> None:
    with pytest.raises(NamingError, match="Label key"):
        validate_labels({"1bad": "value"})


def test_validate_labels_rejects_an_uppercase_value() -> None:
    with pytest.raises(NamingError, match="Label value"):
        validate_labels({"client": "AcmeCorp"})


def test_validate_labels_accepts_a_valid_map() -> None:
    labels = {"client": "acme-corp", "managed-by": "bqlooker"}
    assert validate_labels(labels) == labels
