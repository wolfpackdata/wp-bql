"""The interface every BigQuery backend implements.

Two implementations exist: :mod:`bqlooker.gcp.bigquery` (real) and
:mod:`bqlooker.gcp.memory` (in-memory, used by the tests and by ``--offline``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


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

    def create_dataset(self, state: DatasetState) -> None:
        """Create a dataset with the given state."""
        ...

    def update_dataset(self, state: DatasetState) -> None:
        """Update the managed fields of an existing dataset to match the given state."""
        ...

    def check_permissions(self, permissions: list[str]) -> set[str]:
        """Return the subset of ``permissions`` the caller actually holds on the project."""
        ...
