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

from .blueprint import AccessGrant, Blueprint, DatasetRole, LandingBucket, load_blueprint
from .collect import TransferSource
from .config import Settings
from .errors import ConfigError
from .naming import (
    bucket_name,
    dataset_id,
    normalize_label_value,
    validate_labels,
    validate_slug,
)

# What a consultant gets on the landing bucket, derived from the dataset role they hold so
# the two cannot drift. Client work starts read-only in both places; `objectViewer` is enough
# to see what arrived and diagnose a failed load, and not enough to alter the audit trail.
BUCKET_ROLE_FOR_DATASET_ROLE = {
    "READER": "roles/storage.objectViewer",
    "WRITER": "roles/storage.objectAdmin",
    "OWNER": "roles/storage.objectAdmin",
}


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


class BucketSpec(BaseModel):
    """The fully resolved desired state of the landing bucket."""

    model_config = ConfigDict(extra="forbid")

    name: str
    location: str
    storage_class: str = "STANDARD"
    labels: dict[str, str] = Field(default_factory=dict)
    lifecycle_rules: list[dict[str, object]] = Field(default_factory=list)
    iam_bindings: dict[str, list[str]] = Field(default_factory=dict)
    deletes_objects: bool = Field(
        default=False,
        description="True when a lifecycle rule would delete a client's delivered files.",
    )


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
    transfer_sources: list[TransferSource] = Field(
        default_factory=list,
        description=(
            "Client-hosted FTP/SFTP locations `bql collect` pulls from. Credentials are "
            "referenced by Secret Manager version, never stored here."
        ),
    )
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

    def desired_bucket(self, blueprint: Blueprint | None = None) -> BucketSpec | None:
        """Resolve the blueprint's landing bucket, or ``None`` if it declares none.

        The bucket takes the same labels as the datasets — minus the per-layer ones, which
        mean nothing here — so a billing export attributes storage to the same engagement as
        the query cost. Storage and query cost landing under different labels is how a
        per-client cost figure quietly becomes wrong.
        """
        blueprint = blueprint or self.load_blueprint()
        bucket = blueprint.landing_bucket
        if bucket is None:
            return None

        labels = validate_labels(
            {
                **blueprint.labels,
                "environment": normalize_label_value(self.slug),
                "resource": "landing-bucket",
                **({"client": normalize_label_value(self.client_name)} if self.client_name else {}),
            }
        )

        return BucketSpec(
            name=bucket_name(self.project_id, self.slug, bucket.name_suffix),
            location=self.location,
            storage_class=bucket.storage_class,
            labels=labels,
            lifecycle_rules=_lifecycle_to_api(bucket),
            iam_bindings=self._bucket_bindings(bucket),
            deletes_objects=bucket.deletes_objects,
        )

    def _bucket_bindings(self, bucket: LandingBucket) -> dict[str, list[str]]:
        """Role → members for the landing bucket, derived then merged with blueprint grants.

        Bucket-scoped, never project-level: an `objectAdmin` on one bucket cannot read a
        different client's data in the same project, and a project-level grant can.
        """
        bindings: dict[str, list[str]] = {}

        if self.consultant_email:
            role = BUCKET_ROLE_FOR_DATASET_ROLE[self.consultant_role]
            bindings.setdefault(role, []).append(f"user:{self.consultant_email}")

        for grant in bucket.grants:
            members = bindings.setdefault(grant.role, [])
            if grant.member not in members:
                members.append(grant.member)

        return {role: sorted(set(members)) for role, members in bindings.items()}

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


def _lifecycle_to_api(bucket: LandingBucket) -> list[dict[str, object]]:
    """Render blueprint lifecycle rules into the shape the Cloud Storage API expects."""
    rules: list[dict[str, object]] = []
    for rule in bucket.lifecycle:
        action: dict[str, object] = {"type": rule.action}
        if rule.storage_class is not None:
            action["storageClass"] = rule.storage_class
        rules.append({"action": action, "condition": {"age": rule.age_days}})
    return rules


def _dedupe_grants(grants: list[AccessGrant]) -> list[AccessGrant]:
    merged: dict[tuple[str, str, str], AccessGrant] = {}
    for grant in grants:
        merged[(grant.role, grant.kind, grant.member)] = grant
    return list(merged.values())
