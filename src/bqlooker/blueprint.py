"""The environment blueprint — the declarative description of what an environment is.

A blueprint says *what a standard client-analysis environment looks like*: which dataset
layers exist, what each one is for, how long data lives there, and who gets access. It says
nothing about a specific project or client; that pairing happens in :mod:`bqlooker.environment`.

Blueprints ship as YAML under ``templates/blueprints/`` and users can point at their own
file, which is the customisation seam: "what happens when a new BigQuery project is
onboarded" is answered by editing a blueprint, not by editing code.
"""

from __future__ import annotations

import re
from importlib import resources
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from .errors import BlueprintError
from .naming import validate_slug

# Storage classes Cloud Storage accepts, cheapest-to-read first. Restricting to this set
# keeps a typo in a blueprint from reaching the API as a 400 at create time.
StorageClass = Literal["STANDARD", "NEARLINE", "COLDLINE", "ARCHIVE"]

# Roles granted on the landing bucket. Deliberately excludes `roles/storage.admin`, which
# carries setIamPolicy on the bucket and is a privilege-escalation primitive for the same
# reason `roles/resourcemanager.projectIamAdmin` is at project level.
BucketRole = Literal[
    "roles/storage.objectAdmin",
    "roles/storage.objectUser",
    "roles/storage.objectViewer",
    "roles/storage.objectCreator",
]

# APIs a project must have enabled before an apply can succeed. BigQuery has always been
# required; the other two arrive with the landing bucket — Cloud Storage for the bucket, and
# IAM Credentials for keyless V4 signing of upload URLs.
REQUIRED_APIS = (
    "bigquery.googleapis.com",
    "storage.googleapis.com",
    "iamcredentials.googleapis.com",
)

BUILTIN_BLUEPRINT_PACKAGE = "bqlooker.templates.blueprints"

# BigQuery dataset-level roles, in the form the API expects. Restricting to this set keeps
# a typo in a blueprint from silently producing a binding that grants more than intended.
DatasetRole = Literal["READER", "WRITER", "OWNER"]

MemberKind = Literal["userByEmail", "groupByEmail", "domain", "specialGroup", "iamMember"]


class AccessGrant(BaseModel):
    """One dataset-level access binding."""

    model_config = ConfigDict(extra="forbid")

    role: DatasetRole
    kind: MemberKind
    member: str = Field(min_length=1)
    note: str = ""

    def as_entry(self) -> dict[str, str]:
        """Render as the ``{role, <kind>: <member>}`` shape the BigQuery API expects."""
        return {"role": self.role, self.kind: self.member}


class LifecycleRule(BaseModel):
    """One Cloud Storage lifecycle rule on the landing bucket."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["SetStorageClass", "Delete"]
    age_days: int = Field(ge=1, description="Apply to objects older than this many days.")
    storage_class: StorageClass | None = Field(
        default=None, description="Required for SetStorageClass; meaningless for Delete."
    )

    @model_validator(mode="after")
    def _action_and_storage_class_agree(self) -> LifecycleRule:
        if self.action == "SetStorageClass" and self.storage_class is None:
            raise ValueError("a SetStorageClass rule must name a storage_class")
        if self.action == "Delete" and self.storage_class is not None:
            raise ValueError("a Delete rule cannot name a storage_class")
        return self

    def describe(self) -> str:
        """One line of plain English, for the plan and the generated documents."""
        if self.action == "Delete":
            return f"delete objects {self.age_days} days after they arrive"
        return f"move objects to {self.storage_class} {self.age_days} days after they arrive"


class BucketGrant(BaseModel):
    """One IAM binding on the landing bucket."""

    model_config = ConfigDict(extra="forbid")

    role: BucketRole
    member: str = Field(min_length=1, description="A full IAM member, e.g. user:a@b.com.")
    note: str = ""


class LandingBucket(BaseModel):
    """The Cloud Storage bucket every piece of client raw data lands in.

    The one resource in a blueprint that is not a BigQuery dataset. What is configurable
    here is deliberately narrow: the four settings that decide whether client data can leak
    or be destroyed are enforced by the tool rather than offered as choices, and so do not
    appear as fields. See ``docs/spec/02-environment-blueprint.md``.
    """

    model_config = ConfigDict(extra="forbid")

    name_suffix: str = Field(
        default="landing",
        min_length=1,
        description=(
            "Appended to the project id and environment slug to form the bucket name. The "
            "project id leads because bucket names share one global namespace."
        ),
    )
    storage_class: StorageClass = "STANDARD"
    lifecycle: list[LifecycleRule] = Field(default_factory=list)
    grants: list[BucketGrant] = Field(default_factory=list)

    @field_validator("name_suffix")
    @classmethod
    def _suffix_is_bucket_safe(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", value):
            raise ValueError(
                f"{value!r} is not usable in a bucket name: use lowercase letters, digits and "
                "hyphens, starting with a letter or digit"
            )
        return value

    @property
    def deletes_objects(self) -> bool:
        """True when a lifecycle rule would delete a client's delivered files."""
        return any(rule.action == "Delete" for rule in self.lifecycle)


class Layer(BaseModel):
    """One dataset layer — a stage in the raw → marts pipeline."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, description="Slug appended to the environment prefix.")
    title: str = Field(min_length=1)
    purpose: str = Field(min_length=1, description="What belongs here, in one sentence.")
    alias: str = Field(
        default="",
        description=(
            "Plain-language name for the same layer, emitted as the 'layer-alias' label. "
            "The keys follow dbt's vocabulary, which is standard but not self-explanatory; "
            "the alias keeps a list of datasets readable to someone who has never used dbt."
        ),
    )
    default_table_expiration_days: int | None = Field(default=None, ge=1)
    grants: list[AccessGrant] = Field(default_factory=list)

    @field_validator("key")
    @classmethod
    def _key_is_a_slug(cls, value: str) -> str:
        return validate_slug(value)

    @field_validator("alias")
    @classmethod
    def _alias_is_a_slug_when_set(cls, value: str) -> str:
        return validate_slug(value) if value else value


class Blueprint(BaseModel):
    """A complete, reusable environment definition."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    version: int = Field(default=1, ge=1)
    description: str = ""
    default_location: str = "US"
    serving_layer: str = Field(
        default="",
        description=(
            "The layer BI tools connect to. Named here rather than assumed by the code, so "
            "renaming layers — the documented customisation seam — does not break `bql looker`."
        ),
    )
    layers: Annotated[list[Layer], Field(min_length=1)]
    landing_bucket: LandingBucket | None = Field(
        default=None,
        description=(
            "The Cloud Storage bucket raw data lands in before BigQuery is loaded from it. "
            "Optional so a blueprint can describe datasets alone, but the shipped blueprint "
            "declares one: it is the only supported ingestion path."
        ),
    )
    labels: dict[str, str] = Field(default_factory=dict)
    grants: list[AccessGrant] = Field(
        default_factory=list,
        description="Grants applied to every layer, on top of each layer's own grants.",
    )

    @field_validator("name")
    @classmethod
    def _name_is_a_slug(cls, value: str) -> str:
        return validate_slug(value)

    @field_validator("layers")
    @classmethod
    def _layer_keys_are_unique(cls, value: list[Layer]) -> list[Layer]:
        seen: set[str] = set()
        for layer in value:
            if layer.key in seen:
                raise ValueError(f"duplicate layer key {layer.key!r}")
            seen.add(layer.key)
        return value

    @model_validator(mode="after")
    def _serving_layer_names_a_real_layer(self) -> Blueprint:
        """A `serving_layer` pointing at nothing is a typo that would only surface at
        `bql looker` time, long after the datasets exist. Fail at load instead."""
        if self.serving_layer and self.serving_layer not in {layer.key for layer in self.layers}:
            known = ", ".join(layer.key for layer in self.layers)
            raise ValueError(
                f"serving_layer {self.serving_layer!r} is not one of this blueprint's "
                f"layers: {known}"
            )
        return self

    def serving_layer_or_none(self) -> Layer | None:
        """The layer BI tools connect to, or ``None`` if the blueprint declares none.

        Returning ``None`` rather than guessing is deliberate: pointing a dashboard at the
        wrong layer couples it to a schema expected to churn, and the breakage surfaces as a
        broken chart in front of a client.
        """
        return self.layer(self.serving_layer) if self.serving_layer else None

    def layer(self, key: str) -> Layer:
        """Look up a single layer by key."""
        for candidate in self.layers:
            if candidate.key == key:
                return candidate
        known = ", ".join(layer.key for layer in self.layers)
        raise BlueprintError(f"Blueprint {self.name!r} has no layer {key!r}. Known layers: {known}")

    def grants_for(self, layer: Layer) -> list[AccessGrant]:
        """All grants that apply to one layer: the blueprint-wide ones plus its own.

        Duplicates are collapsed, so listing a grant both globally and on a layer is
        harmless rather than producing a doubled binding.
        """
        merged: dict[tuple[str, str, str], AccessGrant] = {}
        for grant in [*self.grants, *layer.grants]:
            merged[(grant.role, grant.kind, grant.member)] = grant
        return list(merged.values())


def load_blueprint(source: str | Path) -> Blueprint:
    """Load a blueprint by built-in name (``"standard"``) or filesystem path."""
    text, origin = _read_blueprint_source(source)

    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise BlueprintError(f"{origin} is not valid YAML: {exc}") from exc

    if not isinstance(raw, dict):
        raise BlueprintError(f"{origin} must contain a YAML mapping at the top level.")

    try:
        return Blueprint.model_validate(raw)
    except ValidationError as exc:
        raise BlueprintError(f"{origin} is not a valid blueprint:\n{exc}") from exc


def _read_blueprint_source(source: str | Path) -> tuple[str, str]:
    """Return the blueprint text and a human-readable description of where it came from."""
    candidate = Path(source)
    if candidate.suffix in {".yaml", ".yml"} or candidate.exists():
        if not candidate.exists():
            raise BlueprintError(f"Blueprint file {candidate} does not exist.")
        return candidate.read_text(encoding="utf-8"), str(candidate)

    name = str(source)
    available = list_builtin_blueprints()
    if name not in available:
        raise BlueprintError(
            f"No built-in blueprint named {name!r}. Available: {', '.join(available) or 'none'}. "
            "Pass a path to a .yaml file to use your own."
        )
    resource = resources.files(BUILTIN_BLUEPRINT_PACKAGE) / f"{name}.yaml"
    return resource.read_text(encoding="utf-8"), f"built-in blueprint {name!r}"


def list_builtin_blueprints() -> list[str]:
    """Names of the blueprints that ship with the package."""
    root = resources.files(BUILTIN_BLUEPRINT_PACKAGE)
    return sorted(
        entry.name.removesuffix(".yaml") for entry in root.iterdir() if entry.name.endswith(".yaml")
    )
