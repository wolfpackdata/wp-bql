"""The interface every BigQuery backend implements.

Two implementations exist: :mod:`bqlooker.gcp.bigquery` (real) and
:mod:`bqlooker.gcp.memory` (in-memory, used by the tests and by ``--offline``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:  # pragma: no cover - import cycle: loading imports nothing from gcp
    from ..loading import ObjectInfo


@dataclass
class LoadOutcome:
    """What a load job actually did, as far as the audit trail is concerned."""

    job_id: str
    row_count: int


@dataclass
class DatasetState:
    """The observed state of one dataset, in the subset of fields this tool manages."""

    dataset_id: str
    location: str
    friendly_name: str = ""
    description: str = ""
    labels: dict[str, str] = field(default_factory=dict)
    default_table_expiration_ms: int | None = None
    access_entries: list[dict[str, str]] = field(default_factory=list)


@runtime_checkable
class BigQueryGateway(Protocol):
    """The operations the planner and applier need from BigQuery."""

    @property
    def project_id(self) -> str:
        """The Google Cloud project this gateway is bound to."""
        ...

    def get_dataset(self, dataset_id: str) -> DatasetState | None:
        """Return the dataset's current state, or ``None`` if it does not exist."""
        ...

    def list_datasets(self) -> list[str]:
        """Every dataset id in the project."""
        ...

    def list_tables(self, dataset_id: str) -> list[str]:
        """Every table id in one dataset, so a generator can introspect what actually landed."""
        ...

    def create_dataset(self, state: DatasetState) -> None:
        """Create a dataset with the given state."""
        ...

    def update_dataset(self, state: DatasetState) -> None:
        """Update the managed fields of an existing dataset to match the given state."""
        ...

    def check_permissions(self, permissions: list[str]) -> set[str]:
        """Return the subset of ``permissions`` the caller actually holds on the project."""
        ...

    def load_table_from_uri(
        self,
        dataset_id: str,
        table_id: str,
        source_uri: str,
        source_format: str,
        write_disposition: str,
        labels: dict[str, str],
    ) -> LoadOutcome:
        """Load one Cloud Storage object into a raw table, returning the job id and row count."""
        ...

    def append_rows(
        self,
        dataset_id: str,
        table_id: str,
        schema: tuple[tuple[str, str], ...],
        rows: list[dict[str, object]],
    ) -> None:
        """Append rows to a table, creating it from ``schema`` if it does not exist."""
        ...


# The four settings that are enforced rather than offered as blueprint choices. Each is a
# way client data leaks or becomes unrecoverable, so none of them is a decision an operator
# should be able to get wrong from a YAML file:
#
#   * uniform bucket-level access — per-object ACLs are a second, invisible permission
#     system underneath IAM; with them on, a bucket whose IAM policy looks right can still
#     be exposing an object.
#   * public access prevention — a publicly readable bucket is the classic way client data
#     leaks, and `enforced` makes it impossible to make one public later by accident.
#   * object versioning — an overwritten delivery is otherwise gone, and "we keep your
#     original file" has to survive a client re-uploading the same filename.
ENFORCED_UNIFORM_BUCKET_LEVEL_ACCESS = True
ENFORCED_PUBLIC_ACCESS_PREVENTION = "enforced"
ENFORCED_VERSIONING = True


@dataclass
class BucketState:
    """The observed or desired state of the landing bucket, in the fields this tool manages.

    ``iam_bindings`` maps a role to its members, e.g.
    ``{"roles/storage.objectAdmin": ["serviceAccount:bql-acme@..."]}``.
    """

    name: str
    location: str
    storage_class: str = "STANDARD"
    labels: dict[str, str] = field(default_factory=dict)
    uniform_bucket_level_access: bool = ENFORCED_UNIFORM_BUCKET_LEVEL_ACCESS
    public_access_prevention: str = ENFORCED_PUBLIC_ACCESS_PREVENTION
    versioning_enabled: bool = ENFORCED_VERSIONING
    lifecycle_rules: list[dict[str, object]] = field(default_factory=list)
    iam_bindings: dict[str, list[str]] = field(default_factory=dict)

    @property
    def is_secure(self) -> bool:
        """True when all three enforced protections are in place."""
        return (
            self.uniform_bucket_level_access is ENFORCED_UNIFORM_BUCKET_LEVEL_ACCESS
            and self.public_access_prevention == ENFORCED_PUBLIC_ACCESS_PREVENTION
            and self.versioning_enabled is ENFORCED_VERSIONING
        )

    def insecure_settings(self) -> list[str]:
        """Which enforced protections are missing, named for a human."""
        missing: list[str] = []
        if self.uniform_bucket_level_access is not ENFORCED_UNIFORM_BUCKET_LEVEL_ACCESS:
            missing.append("uniform bucket-level access is off")
        if self.public_access_prevention != ENFORCED_PUBLIC_ACCESS_PREVENTION:
            missing.append(
                f"public access prevention is {self.public_access_prevention!r}, not 'enforced'"
            )
        if self.versioning_enabled is not ENFORCED_VERSIONING:
            missing.append("object versioning is off")
        return missing


@runtime_checkable
class StorageGateway(Protocol):
    """The Cloud Storage operations the planner and applier need.

    Separate from :class:`BigQueryGateway` because it is a different service with different
    permissions, and because a blueprint that declares no landing bucket should not need one.
    """

    @property
    def project_id(self) -> str:
        """The Google Cloud project this gateway is bound to."""
        ...

    def get_bucket(self, name: str) -> BucketState | None:
        """Return the bucket's current state, or ``None`` if it does not exist."""
        ...

    def create_bucket(self, state: BucketState) -> None:
        """Create the bucket with the given state, including its IAM bindings."""
        ...

    def update_bucket(self, state: BucketState) -> None:
        """Update the managed fields of an existing bucket. Never removes what it did not add."""
        ...

    def check_permissions(self, permissions: list[str]) -> set[str]:
        """Return the subset of ``permissions`` the caller holds on the project."""
        ...

    def get_object(self, bucket: str, object_path: str) -> ObjectInfo | None:
        """What Cloud Storage knows about one delivered object, or ``None`` if absent.

        The **generation** is the field that matters: two deliveries can share a path, and
        with versioning on both still exist, so the generation is the only thing that tells
        them apart.
        """
        ...

    def sign_upload_url(
        self, bucket: str, object_path: str, expires_in: timedelta, method: str = "PUT"
    ) -> tuple[str, str]:
        """A V4 signed URL that permits one upload to one path, and the identity that signed.

        Must be keyless. An implementation that reaches for a downloaded service-account key
        is a policy violation, not a fallback — see ``bqlooker.ingest``.
        """
        ...

    def list_object_sizes(self, bucket: str, prefix: str) -> dict[str, int]:
        """Object path → size, for everything under ``prefix``.

        Sizes rather than full metadata because that is what collection needs to decide
        whether a remote file is already here, and listing is cheaper than a GET per object.
        """
        ...

    def upload_object(
        self, bucket: str, object_path: str, data: bytes, content_type: str = ""
    ) -> ObjectInfo:
        """Write bytes to the landing bucket and return what Cloud Storage recorded."""
        ...


# The multi-regions BigQuery and Cloud Storage share, mapped to the regional prefixes each
# one contains. A load job requires the bucket and the dataset to be co-located: identical
# locations always work, and a region inside a multi-region works with a dataset in that
# multi-region. Anything else fails at load time, after both resources exist and when
# neither location can still be changed.
MULTI_REGION_MEMBERS = {
    "US": ("us-", "us"),
    "EU": ("europe-", "eu"),
}


def locations_compatible(bucket_location: str, dataset_location: str) -> bool:
    """Can a load job read from a bucket here into a dataset there?

    Deliberately conservative: it returns True only for the two cases Google documents as
    co-located. A false "incompatible" costs a question; a false "compatible" costs an
    environment that can never ingest anything, discovered after both resources exist.
    """
    bucket = (bucket_location or "").strip().lower()
    dataset = (dataset_location or "").strip().lower()
    if not bucket or not dataset:
        return True  # nothing to compare yet; the caller has bigger problems
    if bucket == dataset:
        return True

    for multi_region, prefixes in MULTI_REGION_MEMBERS.items():
        if dataset == multi_region.lower():
            return bucket.startswith(prefixes[0]) or bucket == prefixes[1]
    return False
