"""An in-memory BigQuery gateway.

Used by the test suite, and by ``bql plan --offline`` so the wizard and the plan output can
be demonstrated on a machine with no Google credentials at all. It deliberately enforces
the same invariants the real API does — notably that a dataset's location cannot change
after creation — so a plan that succeeds here is not obviously wrong against the real thing.
"""

from __future__ import annotations

import copy

from ..errors import BqlError
from .gateway import DatasetState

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
