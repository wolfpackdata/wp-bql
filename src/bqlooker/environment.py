"""An environment — a blueprint bound to a real Google Cloud project.

The blueprint is the reusable shape; the environment is one instance of it. Environments
are saved as JSON under the data directory so a later ``plan`` or ``apply`` reproduces
exactly what was provisioned the first time, rather than depending on the operator
remembering which flags they used.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .blueprint import AccessGrant, Blueprint, DatasetRole, load_blueprint
from .config import Settings
from .errors import ConfigError
from .naming import dataset_id, normalize_label_value, validate_labels, validate_slug


class DatasetSpec(BaseModel):
    """The fully resolved desired state of one dataset."""

    model_config = ConfigDict(extra="forbid")

    dataset_id: str
    layer_key: str
    friendly_name: str
    description: str
    location: str
    labels: dict[str, str] = Field(default_factory=dict)
    default_table_expiration_days: int | None = None
    grants: list[AccessGrant] = Field(default_factory=list)

    @property
    def default_table_expiration_ms(self) -> int | None:
        """Expiration in the milliseconds the BigQuery API expects."""
        if self.default_table_expiration_days is None:
            return None
        return self.default_table_expiration_days * 24 * 60 * 60 * 1000


class Environment(BaseModel):
    """One provisioned (or plannable) analytics environment."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(description="Short identifier; also the dataset id prefix.")
    display_name: str
    project_id: str = Field(min_length=6, description="The Google Cloud project id.")
    location: str = "US"
    blueprint_name: str = "standard"
    blueprint_source: str = "standard"
    client_name: str = ""
    consultant_email: str = ""
    consultant_role: DatasetRole = "WRITER"
    extra_grants: list[AccessGrant] = Field(default_factory=list)
    created_at: str = ""
    schema_version: int = 1

    @field_validator("slug")
    @classmethod
    def _slug_is_valid(cls, value: str) -> str:
        return validate_slug(value)

    # ---- desired state ---------------------------------------------------------------

    def load_blueprint(self) -> Blueprint:
        """Load the blueprint this environment was defined against."""
        return load_blueprint(self.blueprint_source)

    def consultant_grants(self) -> list[AccessGrant]:
        """The grant implied by ``consultant_email``, if one is set.

        Deriving this rather than making the caller remember to add it keeps the field from
        being decorative: an environment that names a consultant but grants them nothing is
        a silent failure that only surfaces when they cannot open the dataset.
        """
        if not self.consultant_email:
            return []
        return [
            AccessGrant(
                role=self.consultant_role,
                kind="userByEmail",
                member=self.consultant_email,
                note="Consultant access, derived from consultant_email.",
            )
        ]

    def desired_datasets(self, blueprint: Blueprint | None = None) -> list[DatasetSpec]:
        """Resolve the blueprint into the concrete datasets this environment should have."""
        blueprint = blueprint or self.load_blueprint()

        specs: list[DatasetSpec] = []
        for layer in blueprint.layers:
            labels = validate_labels(
                {
                    **blueprint.labels,
                    "environment": normalize_label_value(self.slug),
                    "layer": normalize_label_value(layer.key),
                    # Only where the two vocabularies differ. A `layer-alias` echoing the
                    # key would be noise on every dataset for no added meaning.
                    **(
                        {"layer-alias": normalize_label_value(layer.alias)}
                        if layer.alias and layer.alias != layer.key
                        else {}
                    ),
                    **(
                        {"client": normalize_label_value(self.client_name)}
                        if self.client_name
                        else {}
                    ),
                }
            )
            grants = _dedupe_grants(
                [*blueprint.grants_for(layer), *self.consultant_grants(), *self.extra_grants]
            )
            specs.append(
                DatasetSpec(
                    dataset_id=dataset_id(self.slug, layer.key),
                    layer_key=layer.key,
                    friendly_name=f"{self.display_name} — {layer.title}",
                    description=layer.purpose.strip(),
                    location=self.location,
                    labels=labels,
                    default_table_expiration_days=layer.default_table_expiration_days,
                    grants=grants,
                )
            )
        return specs

    # ---- persistence -----------------------------------------------------------------

    def path_in(self, settings: Settings) -> Path:
        """Where this environment's saved configuration lives."""
        return settings.environments_dir / f"{self.slug}.json"

    def save(self, settings: Settings) -> Path:
        """Write the environment to the data directory, stamping ``created_at`` once."""
        settings.ensure_directories()
        if not self.created_at:
            self.created_at = datetime.now(UTC).isoformat(timespec="seconds")
        destination = self.path_in(settings)
        destination.write_text(
            json.dumps(self.model_dump(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return destination

    @classmethod
    def load(cls, settings: Settings, slug: str) -> Environment:
        """Load a saved environment by slug."""
        source = settings.environments_dir / f"{slug}.json"
        if not source.exists():
            known = ", ".join(cls.list_slugs(settings)) or "none saved yet"
            raise ConfigError(f"No saved environment named {slug!r}. Known environments: {known}.")
        return cls._from_file(source)

    @classmethod
    def list_all(cls, settings: Settings) -> list[Environment]:
        """Every saved environment, sorted by slug."""
        if not settings.environments_dir.exists():
            return []
        return [cls._from_file(path) for path in sorted(settings.environments_dir.glob("*.json"))]

    @classmethod
    def list_slugs(cls, settings: Settings) -> list[str]:
        """The slugs of every saved environment."""
        if not settings.environments_dir.exists():
            return []
        return sorted(path.stem for path in settings.environments_dir.glob("*.json"))

    @classmethod
    def _from_file(cls, source: Path) -> Environment:
        try:
            payload: Any = json.loads(source.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigError(f"{source} is not valid JSON: {exc}") from exc
        try:
            return cls.model_validate(payload)
        except ValidationError as exc:
            raise ConfigError(f"{source} is not a valid environment file:\n{exc}") from exc


def _dedupe_grants(grants: list[AccessGrant]) -> list[AccessGrant]:
    merged: dict[tuple[str, str, str], AccessGrant] = {}
    for grant in grants:
        merged[(grant.role, grant.kind, grant.member)] = grant
    return list(merged.values())
