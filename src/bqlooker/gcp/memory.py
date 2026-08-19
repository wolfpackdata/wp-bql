"""An in-memory BigQuery gateway.

Used by the test suite, and by ``bql plan --offline`` so the wizard and the plan output can
be demonstrated on a machine with no Google credentials at all. It deliberately enforces
the same invariants the real API does — notably that a dataset's location cannot change
after creation — so a plan that succeeds here is not obviously wrong against the real thing.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta

from ..errors import BqlError
from ..loading import ObjectInfo
from .gateway import BucketState, DatasetState, LoadOutcome

# Everything the applier could conceivably need. The in-memory gateway grants all of them
# unless a test narrows the set.
ALL_PERMISSIONS = frozenset(
    {
        "bigquery.datasets.create",
        "bigquery.datasets.get",
        "bigquery.datasets.update",
        "bigquery.datasets.getIamPolicy",
        "bigquery.datasets.setIamPolicy",
        "bigquery.tables.create",
        "bigquery.jobs.create",
        "resourcemanager.projects.get",
    }
)


class InMemoryBigQueryGateway:
    """A BigQuery stand-in backed by a dictionary."""

    def __init__(
        self,
        project_id: str = "offline-project",
        datasets: dict[str, DatasetState] | None = None,
        granted_permissions: set[str] | None = None,
    ) -> None:
        self._project_id = project_id
        self._datasets: dict[str, DatasetState] = dict(datasets or {})
        self._granted = set(ALL_PERMISSIONS if granted_permissions is None else granted_permissions)
        self.calls: list[tuple[str, str]] = []
        # Tables only exist here once something loads into them, which is enough for the
        # provenance tests: they care what labels and manifest rows a load produced, not
        # about emulating BigQuery storage.
        self.tables: dict[str, dict[str, object]] = {}
        self.loads: list[tuple[str, str, str, str, str]] = []

    @property
    def project_id(self) -> str:
        return self._project_id

    def get_dataset(self, dataset_id: str) -> DatasetState | None:
        self.calls.append(("get_dataset", dataset_id))
        found = self._datasets.get(dataset_id)
        return copy.deepcopy(found) if found else None

    def list_datasets(self) -> list[str]:
        self.calls.append(("list_datasets", ""))
        return sorted(self._datasets)

    def list_tables(self, dataset_id: str) -> list[str]:
        self.calls.append(("list_tables", dataset_id))
        prefix = f"{dataset_id}."
        return sorted(key[len(prefix) :] for key in self.tables if key.startswith(prefix))

    def create_dataset(self, state: DatasetState) -> None:
        self.calls.append(("create_dataset", state.dataset_id))
        if state.dataset_id in self._datasets:
            raise BqlError(f"Dataset {state.dataset_id!r} already exists.")
        self._datasets[state.dataset_id] = copy.deepcopy(state)

    def update_dataset(self, state: DatasetState) -> None:
        self.calls.append(("update_dataset", state.dataset_id))
        existing = self._datasets.get(state.dataset_id)
        if existing is None:
            raise BqlError(f"Dataset {state.dataset_id!r} does not exist.")
        if existing.location != state.location:
            raise BqlError(
                f"Dataset {state.dataset_id!r} is in {existing.location!r}; a dataset's "
                "location cannot be changed after creation."
            )
        self._datasets[state.dataset_id] = copy.deepcopy(state)

    def check_permissions(self, permissions: list[str]) -> set[str]:
        self.calls.append(("check_permissions", ",".join(sorted(permissions))))
        return {permission for permission in permissions if permission in self._granted}

    # ---- loading ---------------------------------------------------------------------

    def load_table_from_uri(
        self,
        dataset_id: str,
        table_id: str,
        source_uri: str,
        source_format: str,
        write_disposition: str,
        labels: dict[str, str],
    ) -> LoadOutcome:
        self.calls.append(("load_table_from_uri", f"{dataset_id}.{table_id}"))
        if dataset_id not in self._datasets:
            raise BqlError(f"Dataset {dataset_id!r} does not exist. Run `bql apply` first.")
        self.tables.setdefault(f"{dataset_id}.{table_id}", {"labels": {}, "rows": []})
        self.tables[f"{dataset_id}.{table_id}"]["labels"] = dict(labels)
        # A deterministic job id and row count: the offline path demonstrates the shape of a
        # load, and pretending to know how many rows a file has would be a lie either way.
        self.loads.append((dataset_id, table_id, source_uri, source_format, write_disposition))
        return LoadOutcome(job_id=f"offline-load-{len(self.loads)}", row_count=0)

    def append_rows(
        self,
        dataset_id: str,
        table_id: str,
        schema: tuple[tuple[str, str], ...],
        rows: list[dict[str, object]],
    ) -> None:
        self.calls.append(("append_rows", f"{dataset_id}.{table_id}"))
        if dataset_id not in self._datasets:
            raise BqlError(f"Dataset {dataset_id!r} does not exist. Run `bql apply` first.")
        table = self.tables.setdefault(f"{dataset_id}.{table_id}", {"labels": {}, "rows": []})
        declared = {name for name, _ in schema}
        for row in rows:
            unknown = set(row) - declared
            if unknown:
                raise BqlError(
                    f"Row has columns the schema does not declare: {', '.join(sorted(unknown))}"
                )
        table["rows"].extend(copy.deepcopy(rows))


# Storage permissions the applier could need. Same shape as ALL_PERMISSIONS above: the
# in-memory gateway grants everything unless a test narrows the set.
ALL_STORAGE_PERMISSIONS = frozenset(
    {
        "storage.buckets.create",
        "storage.buckets.get",
        "storage.buckets.update",
        "storage.buckets.getIamPolicy",
        "storage.buckets.setIamPolicy",
        "storage.objects.create",
        "storage.objects.get",
        "storage.objects.list",
    }
)


class InMemoryStorageGateway:
    """A Cloud Storage stand-in backed by a dictionary.

    Enforces the one invariant the real API does that matters most here: a bucket's location
    cannot change after creation. A plan that succeeds against this is not obviously wrong
    against the real thing.
    """

    def __init__(
        self,
        project_id: str = "offline-project",
        buckets: dict[str, BucketState] | None = None,
        granted_permissions: set[str] | None = None,
        objects: dict[str, ObjectInfo] | None = None,
    ) -> None:
        self._project_id = project_id
        self._buckets: dict[str, BucketState] = dict(buckets or {})
        # Keyed by the full gs:// URI, so a test can seed two generations of the same path
        # and check that the manifest tells them apart.
        self._objects: dict[str, ObjectInfo] = dict(objects or {})
        self._generation = 1_000_000
        self._granted = set(
            ALL_STORAGE_PERMISSIONS if granted_permissions is None else granted_permissions
        )
        self.calls: list[tuple[str, str]] = []

    @property
    def project_id(self) -> str:
        return self._project_id

    def get_bucket(self, name: str) -> BucketState | None:
        self.calls.append(("get_bucket", name))
        found = self._buckets.get(name)
        return copy.deepcopy(found) if found else None

    def create_bucket(self, state: BucketState) -> None:
        self.calls.append(("create_bucket", state.name))
        if state.name in self._buckets:
            raise BqlError(f"Bucket {state.name!r} already exists.")
        self._buckets[state.name] = copy.deepcopy(state)

    def update_bucket(self, state: BucketState) -> None:
        self.calls.append(("update_bucket", state.name))
        existing = self._buckets.get(state.name)
        if existing is None:
            raise BqlError(f"Bucket {state.name!r} does not exist.")
        if existing.location.upper() != state.location.upper():
            raise BqlError(
                f"Bucket {state.name!r} is in {existing.location!r}; a bucket's location "
                "cannot be changed after creation."
            )
        self._buckets[state.name] = copy.deepcopy(state)

    def check_permissions(self, permissions: list[str]) -> set[str]:
        self.calls.append(("check_permissions", ",".join(sorted(permissions))))
        return {permission for permission in permissions if permission in self._granted}

    def get_object(self, bucket: str, object_path: str) -> ObjectInfo | None:
        self.calls.append(("get_object", f"{bucket}/{object_path}"))
        return self._objects.get(f"gs://{bucket}/{object_path}")

    def list_object_sizes(self, bucket: str, prefix: str) -> dict[str, int]:
        self.calls.append(("list_object_sizes", f"{bucket}/{prefix}"))
        head = f"gs://{bucket}/"
        return {
            uri[len(head) :]: info.size_bytes
            for uri, info in self._objects.items()
            if uri.startswith(head + prefix)
        }

    def upload_object(
        self, bucket: str, object_path: str, data: bytes, content_type: str = ""
    ) -> ObjectInfo:
        self.calls.append(("upload_object", f"{bucket}/{object_path}"))
        if bucket not in self._buckets:
            raise BqlError(f"Bucket {bucket!r} does not exist. Run `bql apply` first.")
        uri = f"gs://{bucket}/{object_path}"
        # A monotonically increasing stand-in generation, so a test can overwrite an object
        # and still tell the two versions apart the way real versioning would.
        self._generation += 1
        info = ObjectInfo(
            uri=uri,
            generation=str(self._generation),
            size_bytes=len(data),
            updated_at=datetime.now(UTC),
            content_type=content_type,
        )
        self._objects[uri] = info
        return info

    def sign_upload_url(
        self, bucket: str, object_path: str, expires_in: timedelta, method: str = "PUT"
    ) -> tuple[str, str]:
        """A recognisably fake signed URL, so ``--offline`` can demonstrate the whole flow.

        Deliberately not URL-shaped enough to be mistaken for a real one if it is pasted
        somewhere: the point of the offline path is to show the operator what the command
        does, not to hand them something that looks live and silently is not.
        """
        self.calls.append(("sign_upload_url", f"{bucket}/{object_path}"))
        if bucket not in self._buckets:
            raise BqlError(
                f"Bucket {bucket!r} does not exist, so there is nowhere to upload to. "
                "Run `bql apply` first."
            )
        seconds = int(expires_in.total_seconds())
        return (
            f"https://storage.googleapis.com/{bucket}/{object_path}"
            f"?X-Goog-Signature=OFFLINE-NOT-A-REAL-SIGNATURE&X-Goog-Expires={seconds}",
            "offline (nothing was signed)",
        )
