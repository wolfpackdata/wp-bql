"""The environment blueprint — the declarative description of what an environment is.

A blueprint says *what a standard client-analysis environment looks like*: which dataset
layers exist, what each one is for, how long data lives there, and who gets access. It says
nothing about a specific project or client; that pairing happens in :mod:`bqlooker.environment`.

Blueprints ship as YAML under ``templates/blueprints/`` and users can point at their own
file, which is the customisation seam: "what happens when a new BigQuery project is
onboarded" is answered by editing a blueprint, not by editing code.
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .errors import BlueprintError
from .naming import validate_slug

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


class Layer(BaseModel):
    """One dataset layer — a stage in the raw → analysis pipeline."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, description="Slug appended to the environment prefix.")
    title: str = Field(min_length=1)
    purpose: str = Field(min_length=1, description="What belongs here, in one sentence.")
    default_table_expiration_days: int | None = Field(default=None, ge=1)
    grants: list[AccessGrant] = Field(default_factory=list)

    @field_validator("key")
    @classmethod
    def _key_is_a_slug(cls, value: str) -> str:
        return validate_slug(value)


class Blueprint(BaseModel):
    """A complete, reusable environment definition."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    version: int = Field(default=1, ge=1)
    description: str = ""
    default_location: str = "US"
    layers: Annotated[list[Layer], Field(min_length=1)]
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
