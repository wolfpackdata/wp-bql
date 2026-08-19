"""The real BigQuery gateway.

``google.cloud.bigquery`` is imported lazily inside the constructor rather than at module
scope, so the package imports cleanly when the ``gcp`` extra is not installed and the
failure, when it comes, is a clear instruction rather than an ImportError traceback.
"""

from __future__ import annotations

from typing import Any

from ..errors import BqlError, GoogleCloudUnavailable
from .auth import DEFAULT_SCOPES, resolve_credentials
from .gateway import DatasetState, LoadOutcome

# The managed fields — the only ones this tool will ever overwrite on an existing dataset.
# Anything else a human set in the console is left alone.
MANAGED_FIELDS = [
    "friendly_name",
    "description",
    "labels",
    "default_table_expiration_ms",
    "access_entries",
]


class BigQueryGateway:
    """Talks to a real BigQuery project."""

    def __init__(self, project_id: str, impersonate_service_account: str | None = None) -> None:
        try:
            from google.cloud import bigquery
        except ImportError as exc:  # pragma: no cover - exercised only without the gcp extra
            raise GoogleCloudUnavailable(str(exc)) from exc

        resolved = resolve_credentials(impersonate_service_account, DEFAULT_SCOPES)
        self._bigquery = bigquery
        self._project_id = project_id
        self.credential_source = resolved.source
        self._client = bigquery.Client(project=project_id, credentials=resolved.credentials)

    @property
    def project_id(self) -> str:
        return self._project_id

    # ---- reads -----------------------------------------------------------------------

    def get_dataset(self, dataset_id: str) -> DatasetState | None:
        from google.api_core import exceptions as api_exceptions

        try:
            dataset = self._client.get_dataset(f"{self._project_id}.{dataset_id}")
        except api_exceptions.NotFound:
            return None
        except api_exceptions.Forbidden as exc:
            raise BqlError(
                f"Not permitted to read dataset {dataset_id!r} in project "
                f"{self._project_id!r}: {exc.message}"
            ) from exc

        return DatasetState(
            dataset_id=dataset.dataset_id,
            location=dataset.location or "",
            friendly_name=dataset.friendly_name or "",
            description=dataset.description or "",
            labels=dict(dataset.labels or {}),
            default_table_expiration_ms=dataset.default_table_expiration_ms,
            access_entries=[_entry_to_dict(entry) for entry in dataset.access_entries],
        )

    def list_datasets(self) -> list[str]:
        return sorted(item.dataset_id for item in self._client.list_datasets(self._project_id))

    def list_tables(self, dataset_id: str) -> list[str]:
        from google.api_core import exceptions as api_exceptions

        try:
            items = self._client.list_tables(f"{self._project_id}.{dataset_id}")
        except api_exceptions.NotFound:
            return []
        return sorted(item.table_id for item in items)

    # ---- writes ----------------------------------------------------------------------

    def create_dataset(self, state: DatasetState) -> None:
        dataset = self._bigquery.Dataset(f"{self._project_id}.{state.dataset_id}")
        dataset.location = state.location
        self._apply_managed_fields(dataset, state)
        self._client.create_dataset(dataset)

    def update_dataset(self, state: DatasetState) -> None:
        dataset = self._client.get_dataset(f"{self._project_id}.{state.dataset_id}")
        self._apply_managed_fields(dataset, state)
        self._client.update_dataset(dataset, MANAGED_FIELDS)

    def _apply_managed_fields(self, dataset: Any, state: DatasetState) -> None:
        dataset.friendly_name = state.friendly_name or None
        dataset.description = state.description or None
        dataset.labels = dict(state.labels)
        dataset.default_table_expiration_ms = state.default_table_expiration_ms
        dataset.access_entries = [
            self._bigquery.AccessEntry(
                role=entry["role"],
                entity_type=_entity_type_of(entry),
                entity_id=_entity_id_of(entry),
            )
            for entry in state.access_entries
        ]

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
        """Load one Cloud Storage object into a raw table and label it with its provenance.

        Schema is auto-detected. Raw is defined as the source data exactly as supplied, so
        imposing a schema here would be the first edit to a layer that is supposed to have
        none — a wrong column type belongs in staging, where fixing it is cheap and visible.
        """
        job_config = self._bigquery.LoadJobConfig(
            source_format=source_format,
            write_disposition=write_disposition,
            autodetect=True,
            labels=dict(labels),
        )
        if source_format == "CSV":
            job_config.skip_leading_rows = 1

        destination = f"{self._project_id}.{dataset_id}.{table_id}"
        job = self._client.load_table_from_uri(source_uri, destination, job_config=job_config)
        job.result()  # block: a manifest row written before the load finished would be a lie

        # Label the table as well as the job. The job's labels are only visible to someone
        # who goes looking through job history; the table's are next to the data.
        table = self._client.get_table(destination)
        table.labels = {**(table.labels or {}), **labels}
        self._client.update_table(table, ["labels"])

        return LoadOutcome(job_id=str(job.job_id), row_count=int(job.output_rows or 0))

    def append_rows(
        self,
        dataset_id: str,
        table_id: str,
        schema: tuple[tuple[str, str], ...],
        rows: list[dict[str, object]],
    ) -> None:
        """Append rows, creating the table from ``schema`` when it does not exist yet."""
        from google.api_core import exceptions as api_exceptions

        destination = f"{self._project_id}.{dataset_id}.{table_id}"
        fields = [self._bigquery.SchemaField(name, kind) for name, kind in schema]

        try:
            self._client.get_table(destination)
        except api_exceptions.NotFound:
            self._client.create_table(self._bigquery.Table(destination, schema=fields))

        errors = self._client.insert_rows_json(destination, rows)
        if errors:
            raise BqlError(
                f"Could not write the load manifest to {destination}: {errors}. The data loaded, "
                "but its provenance was not recorded — re-run to record it."
            )

    # ---- permissions -----------------------------------------------------------------

    def check_permissions(self, permissions: list[str]) -> set[str]:
        """Ask Cloud Resource Manager which of these permissions the caller actually holds.

        This is the pre-flight seam: knowing up front that ``bigquery.datasets.create`` is
        missing is far better than discovering it after three of four datasets exist.
        """
        try:
            from google.cloud import resourcemanager_v3
        except ImportError as exc:  # pragma: no cover - exercised only without the gcp extra
            raise GoogleCloudUnavailable(str(exc)) from exc

        from google.iam.v1 import iam_policy_pb2

        client = resourcemanager_v3.ProjectsClient()
        request = iam_policy_pb2.TestIamPermissionsRequest(
            resource=f"projects/{self._project_id}", permissions=permissions
        )
        response = client.test_iam_permissions(request=request)
        return set(response.permissions)


def _entry_to_dict(entry: Any) -> dict[str, str]:
    """Normalise a BigQuery ``AccessEntry`` into the ``{role, kind: member}`` shape."""
    return {"role": entry.role or "", str(entry.entity_type): str(entry.entity_id)}


def _entity_type_of(entry: dict[str, str]) -> str:
    for key in entry:
        if key != "role":
            return key
    raise BqlError(f"Access entry {entry!r} names no member.")


def _entity_id_of(entry: dict[str, str]) -> str:
    return entry[_entity_type_of(entry)]
