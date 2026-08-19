"""Loading raw from the bucket, and recording where each table came from.

The product claims any number on a dashboard traces back to the file it came from. With
bucket-first ingestion that chain spans two systems, so these tests are mostly about the
link between them holding under the case that actually breaks it: two deliveries sharing a
filename.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

import bqlooker
from bqlooker.errors import BqlError, ConfigError
from bqlooker.gcp.gateway import DatasetState
from bqlooker.gcp.memory import InMemoryBigQueryGateway
from bqlooker.loading import (
    MANIFEST_SCHEMA,
    MANIFEST_TABLE,
    WRITE_DISPOSITION,
    LoadRecord,
    ObjectInfo,
    raw_dataset_of,
    source_format_for,
    table_name_for,
    validate_table_name,
)
from bqlooker.naming import validate_labels

WHEN = datetime(2026, 8, 19, 21, 4, tzinfo=UTC)


def _object(path: str, generation: str = "1755640000000001") -> ObjectInfo:
    return ObjectInfo(
        uri=f"gs://acme-analytics-4821-acme-landing/{path}",
        generation=generation,
        size_bytes=4096,
        updated_at=WHEN,
    )


# ---- deriving the destination ----------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("acme-corp/shopify/2026/08/19/q3-orders.csv", "q3_orders"),
        ("a/b/Customers.PARQUET", "customers"),
        ("a/b/2026-summary.json", "t_2026_summary"),
        ("a/b/weird---name__here.csv", "weird_name_here"),
    ],
)
def test_the_table_name_is_derived_from_the_filename(path: str, expected: str) -> None:
    """Derived rather than asked, so the same file delivered monthly lands in the same table
    without anyone having to remember which name they used last time."""
    assert table_name_for(path) == expected


def test_an_underivable_table_name_says_to_pass_one() -> None:
    with pytest.raises(ConfigError, match="Pass --table"):
        table_name_for("a/b/---.csv")


def test_an_explicit_table_name_is_validated_against_bigquerys_rules() -> None:
    assert validate_table_name("q3_orders") == "q3_orders"
    with pytest.raises(ConfigError):
        validate_table_name("3rd-quarter")


@pytest.mark.parametrize(
    ("path", "fmt"),
    [
        ("a.csv", "CSV"),
        ("a.JSONL", "NEWLINE_DELIMITED_JSON"),
        ("a.parquet", "PARQUET"),
        ("a.avro", "AVRO"),
    ],
)
def test_the_source_format_comes_from_the_extension(path: str, fmt: str) -> None:
    assert source_format_for(path) == fmt


def test_an_unknown_extension_is_refused_rather_than_guessed() -> None:
    """A misidentified format produces a load that succeeds and writes nonsense into the one
    layer that has to be trustworthy."""
    with pytest.raises(ConfigError, match="Cannot tell what format"):
        source_format_for("a/b/export.dat")


def test_loading_into_an_environment_that_was_never_applied_says_so() -> None:
    with pytest.raises(ConfigError, match="Run `bql apply` first"):
        raw_dataset_of(["acme_staging"], "raw", "acme")


# ---- the manifest row -------------------------------------------------------------------


def test_the_manifest_row_fills_exactly_the_declared_schema() -> None:
    """A row with a column the schema does not declare is rejected by BigQuery at insert
    time, which would mean the data loaded and its provenance did not."""
    record = LoadRecord(
        destination_table="q3_orders", source=_object("a/b.csv"), source_format="CSV"
    )
    assert set(record.as_row()) == {name for name, _ in MANIFEST_SCHEMA}


def test_the_manifest_records_the_full_uri_and_the_generation() -> None:
    record = LoadRecord(
        destination_table="q3_orders",
        source=_object("acme-corp/shopify/2026/08/19/q3-orders.csv", generation="17556400000001"),
        source_format="CSV",
    )
    row = record.as_row()
    assert row["source_uri"].endswith("/acme-corp/shopify/2026/08/19/q3-orders.csv")
    assert row["source_generation"] == "17556400000001"
    assert row["write_disposition"] == WRITE_DISPOSITION


def test_two_deliveries_of_the_same_filename_are_distinguishable_in_the_manifest() -> None:
    """The case that breaks a lineage claim. With versioning on, both objects still exist and
    the path alone cannot tell them apart — the generation is the only thing that can."""
    first = LoadRecord(
        destination_table="orders", source=_object("acme/x/export.csv", "111"), source_format="CSV"
    )
    second = LoadRecord(
        destination_table="orders", source=_object("acme/x/export.csv", "222"), source_format="CSV"
    )

    assert first.as_row()["source_uri"] == second.as_row()["source_uri"]
    assert first.as_row()["source_generation"] != second.as_row()["source_generation"]


# ---- the table labels -------------------------------------------------------------------


def test_provenance_labels_survive_bigquerys_label_rules() -> None:
    """A `gs://` URI cannot be a label value — 63 characters, no slashes, no colons — so the
    labels carry the basename and generation. Emitting the URI would fail at apply time."""
    record = LoadRecord(
        destination_table="orders",
        source=_object("acme-corp/shopify/2026/08/19/q3-orders.csv"),
        source_format="CSV",
        loaded_at=WHEN,
    )
    labels = record.labels()

    validate_labels(labels)  # raises if BigQuery would reject any of them
    assert labels["source-object"] == "q3-orders.csv".replace(".", "-")
    assert labels["source-generation"] == "1755640000000001"
    assert labels["loaded-on"] == "2026-08-19"


def test_the_labels_name_the_last_load_not_the_history() -> None:
    """Deliberate: labels are a pointer, the manifest is the record. Trying to keep a history
    in labels would hit the 64-label ceiling and lose the oldest entries silently."""
    record = LoadRecord(destination_table="orders", source=_object("a/b.csv"), source_format="CSV")
    assert set(record.labels()) == {"source-object", "source-generation", "loaded-on"}


# ---- the load itself --------------------------------------------------------------------


def test_a_load_labels_the_table_and_records_a_manifest_row() -> None:
    gateway = InMemoryBigQueryGateway(project_id="p")
    gateway.create_dataset(DatasetState(dataset_id="acme_raw", location="US"))

    record = LoadRecord(
        destination_table="q3_orders", source=_object("acme/x/q3-orders.csv"), source_format="CSV"
    )
    outcome = gateway.load_table_from_uri(
        "acme_raw", "q3_orders", record.source.uri, "CSV", WRITE_DISPOSITION, record.labels()
    )
    record.load_job_id = outcome.job_id
    gateway.append_rows("acme_raw", MANIFEST_TABLE, MANIFEST_SCHEMA, [record.as_row()])

    assert gateway.tables["acme_raw.q3_orders"]["labels"]["source-generation"] == (
        "1755640000000001"
    )
    manifest_rows = gateway.tables[f"acme_raw.{MANIFEST_TABLE}"]["rows"]
    assert len(manifest_rows) == 1
    assert manifest_rows[0]["load_job_id"] == outcome.job_id


def test_no_code_path_can_truncate_the_raw_table() -> None:
    """Raw is append-only and is the audit trail. Correcting a bad load means loading the
    corrected object, not erasing the evidence of the first attempt.

    Checked against string *literals* in the parsed source rather than the raw text, so the
    test tracks what the code can do rather than what the comments happen to mention.
    """
    import ast
    import pathlib

    assert WRITE_DISPOSITION == "WRITE_APPEND"

    package = pathlib.Path(bqlooker.__file__).parent
    offenders = []
    for module in sorted(package.rglob("*.py")):
        tree = ast.parse(module.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value == "WRITE_TRUNCATE":
                offenders.append(f"{module.name}:{node.lineno}")
    assert offenders == []


def test_loading_into_a_dataset_that_does_not_exist_says_to_apply_first() -> None:
    gateway = InMemoryBigQueryGateway(project_id="p")
    with pytest.raises(BqlError, match="Run `bql apply` first"):
        gateway.load_table_from_uri("acme_raw", "t", "gs://b/o.csv", "CSV", WRITE_DISPOSITION, {})


def test_a_manifest_row_with_an_undeclared_column_is_rejected() -> None:
    gateway = InMemoryBigQueryGateway(project_id="p")
    gateway.create_dataset(DatasetState(dataset_id="acme_raw", location="US"))
    with pytest.raises(BqlError, match="columns the schema does not declare"):
        gateway.append_rows(
            "acme_raw", MANIFEST_TABLE, MANIFEST_SCHEMA, [{"loaded_at": "x", "nonsense": 1}]
        )
