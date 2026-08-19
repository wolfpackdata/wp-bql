"""Loading raw from the landing bucket, with the source object recorded.

The product's central claim is that any number on a dashboard traces back to the file it came
from. With bucket-first ingestion that chain spans two systems — an object in Cloud Storage
and a table in BigQuery — so without an explicit link it has a gap exactly where the audit
trail is meant to be strongest, and "we keep your original file" stops being demonstrable the
moment there are two similarly-named deliveries.

Provenance is recorded in two places, because neither is sufficient alone:

* **Table labels** name the *last* load. They are cheap, visible in the console next to the
  table, and survive nothing being queried. They cannot hold a ``gs://`` URI — BigQuery label
  values are capped at 63 characters and forbid slashes — so they carry the object's basename
  and its generation, which is enough to find it.
* **A manifest table** holds the full history: every load, with the complete URI, the
  generation, the size, the job id and the row count. This is what makes a reload a lookup
  rather than a reconstruction.

The **generation** matters more than it looks. Two deliveries can share a path, and object
versioning means both still exist; the generation is the only thing that distinguishes them.
A manifest keyed on path alone would quietly claim a table came from a file it did not.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

from .errors import ConfigError
from .naming import normalize_label_value, validate_dataset_id

# Where the load history lives, inside the raw dataset itself so it travels with the data it
# describes. Not underscore-prefixed: BigQuery treats some `_`-leading names specially, and a
# manifest nobody can find is not much of an audit trail.
MANIFEST_TABLE = "bql_load_manifest"

MANIFEST_SCHEMA: tuple[tuple[str, str], ...] = (
    ("loaded_at", "TIMESTAMP"),
    ("destination_table", "STRING"),
    ("source_uri", "STRING"),
    ("source_generation", "STRING"),
    ("source_size_bytes", "INTEGER"),
    ("source_updated_at", "TIMESTAMP"),
    ("source_format", "STRING"),
    ("load_job_id", "STRING"),
    ("row_count", "INTEGER"),
    ("write_disposition", "STRING"),
)

# Extension → BigQuery source format. Deliberately a closed set: guessing wrong produces a
# load that succeeds and puts garbage in the audit trail, which is worse than refusing.
SOURCE_FORMATS: dict[str, str] = {
    ".csv": "CSV",
    ".tsv": "CSV",
    ".json": "NEWLINE_DELIMITED_JSON",
    ".jsonl": "NEWLINE_DELIMITED_JSON",
    ".ndjson": "NEWLINE_DELIMITED_JSON",
    ".parquet": "PARQUET",
    ".avro": "AVRO",
    ".orc": "ORC",
}

# Raw is append-only and is the audit trail. Nothing here offers WRITE_TRUNCATE: correcting a
# bad load means loading the corrected object, not erasing the evidence of the first attempt.
WRITE_DISPOSITION = "WRITE_APPEND"

TABLE_ID_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True)
class ObjectInfo:
    """What Cloud Storage knows about one delivered object."""

    uri: str
    generation: str
    size_bytes: int
    updated_at: datetime
    content_type: str = ""


@dataclass
class LoadRecord:
    """One row of the manifest: which object became which table, and when."""

    destination_table: str
    source: ObjectInfo
    source_format: str
    load_job_id: str = ""
    row_count: int = 0
    loaded_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    write_disposition: str = WRITE_DISPOSITION

    def as_row(self) -> dict[str, object]:
        """The manifest row, in the column order :data:`MANIFEST_SCHEMA` declares."""
        return {
            "loaded_at": self.loaded_at.isoformat(),
            "destination_table": self.destination_table,
            "source_uri": self.source.uri,
            "source_generation": self.source.generation,
            "source_size_bytes": self.source.size_bytes,
            "source_updated_at": self.source.updated_at.isoformat(),
            "source_format": self.source_format,
            "load_job_id": self.load_job_id,
            "row_count": self.row_count,
            "write_disposition": self.write_disposition,
        }

    def labels(self) -> dict[str, str]:
        """Provenance labels for the loaded table — the *last* load, not the history.

        A ``gs://`` URI cannot be a label value: BigQuery caps them at 63 characters and
        allows only lowercase letters, digits, underscores and dashes, which rules out the
        slashes and the colon. So the labels carry the basename and the generation, which
        together are enough to find the object; the full URI lives in the manifest.
        """
        return {
            "source-object": normalize_label_value(self.source.uri.rsplit("/", 1)[-1]),
            "source-generation": normalize_label_value(self.source.generation),
            "loaded-on": self.loaded_at.strftime("%Y-%m-%d"),
        }


def source_format_for(object_path: str) -> str:
    """The BigQuery source format implied by a delivered file's extension.

    Refuses rather than guesses. A misidentified format produces a load that succeeds and
    writes nonsense into the layer whose entire job is to be trustworthy.
    """
    suffix = _suffix_of(object_path)
    if suffix not in SOURCE_FORMATS:
        known = ", ".join(sorted(SOURCE_FORMATS))
        raise ConfigError(
            f"Cannot tell what format {object_path!r} is from its extension. Known extensions: "
            f"{known}. Rename the object or pass --format explicitly — guessing would risk "
            "loading nonsense into the raw layer, which is the one layer that has to be right."
        )
    return SOURCE_FORMATS[suffix]


def table_name_for(object_path: str) -> str:
    """The raw table a delivered object loads into, derived from its filename.

    ``acme-corp/shopify/2026/08/19/q3-orders.csv`` becomes ``q3_orders``. Derived rather than
    asked, so the same file delivered monthly lands in the same table without anyone having
    to remember which name they used last time.
    """
    basename = object_path.rsplit("/", 1)[-1]
    stem = basename[: -len(_suffix_of(object_path))] if _suffix_of(object_path) else basename
    candidate = re.sub(r"[^A-Za-z0-9]+", "_", stem).strip("_").lower()
    candidate = re.sub(r"_{2,}", "_", candidate)
    if candidate and candidate[0].isdigit():
        candidate = f"t_{candidate}"
    if not candidate or not TABLE_ID_PATTERN.match(candidate):
        raise ConfigError(
            f"Cannot derive a BigQuery table name from {object_path!r}. Pass --table to name "
            "it explicitly."
        )
    return candidate


def validate_table_name(candidate: str) -> str:
    """Validate an explicitly-supplied table name against BigQuery's rules."""
    if not TABLE_ID_PATTERN.match(candidate) or len(candidate) > 1024:
        raise ConfigError(
            f"Table name {candidate!r} is invalid. BigQuery table names may contain letters, "
            "digits and underscores, and may not start with a digit."
        )
    return candidate


def raw_dataset_of(dataset_ids: list[str], raw_layer_key: str, slug: str) -> str:
    """The raw dataset id for an environment, validated before it reaches an API call."""
    expected = f"{slug}_{raw_layer_key}"
    if expected not in dataset_ids:
        raise ConfigError(
            f"This environment has no {expected!r} dataset. Run `bql apply` first, or check "
            "that the blueprint still declares a raw layer."
        )
    return validate_dataset_id(expected)


def _suffix_of(object_path: str) -> str:
    basename = object_path.rsplit("/", 1)[-1].lower()
    _, dot, suffix = basename.rpartition(".")
    return f".{suffix}" if dot else ""
