"""Plan and apply: diff desired state against observed state, then reconcile.

Every mutation goes through a plan first. Nothing in this module writes to BigQuery unless
it was named in a plan the operator could read — which is the whole point, because the
alternative is a tool that silently rewrites access on a client's data.

The engine is deliberately additive. It creates datasets and updates the fields it manages;
it never deletes a dataset and never removes an access entry it did not put there. Removing
things is a decision a human should make in the console, with the audit trail that carries.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from .blueprint import Blueprint
from .environment import DatasetSpec, Environment
from .gcp.gateway import BigQueryGateway, DatasetState


class ActionKind(StrEnum):
    """What a single plan step does."""

    CREATE_DATASET = "create-dataset"
    UPDATE_DATASET = "update-dataset"
    NO_CHANGE = "no-change"


@dataclass
class Action:
    """One step in a plan."""

    kind: ActionKind
    dataset_id: str
    reasons: list[str] = field(default_factory=list)
    desired: DatasetState | None = None

    @property
    def is_change(self) -> bool:
        return self.kind is not ActionKind.NO_CHANGE


@dataclass
class Plan:
    """An ordered set of actions that would bring a project to the desired state."""

    project_id: str
    environment_slug: str
    actions: list[Action] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def changes(self) -> list[Action]:
        return [action for action in self.actions if action.is_change]

    @property
    def is_empty(self) -> bool:
        """True when the project already matches the blueprint."""
        return not self.changes

    def summary(self) -> str:
        creates = sum(1 for a in self.changes if a.kind is ActionKind.CREATE_DATASET)
        updates = sum(1 for a in self.changes if a.kind is ActionKind.UPDATE_DATASET)
        unchanged = len(self.actions) - len(self.changes)
        return f"{creates} to create, {updates} to update, {unchanged} already correct"


def build_plan(
    gateway: BigQueryGateway,
    environment: Environment,
    blueprint: Blueprint | None = None,
) -> Plan:
    """Compare the environment's desired datasets against what the project actually has."""
    blueprint = blueprint or environment.load_blueprint()
    plan = Plan(project_id=gateway.project_id, environment_slug=environment.slug)

    for spec in environment.desired_datasets(blueprint):
        desired = _spec_to_state(spec)
        observed = gateway.get_dataset(spec.dataset_id)

        if observed is None:
            plan.actions.append(
                Action(
                    kind=ActionKind.CREATE_DATASET,
                    dataset_id=spec.dataset_id,
                    reasons=[f"does not exist in {gateway.project_id}"],
                    desired=desired,
                )
            )
            continue

        if observed.location and observed.location.upper() != desired.location.upper():
            # Not fixable: BigQuery dataset locations are immutable. Surface it loudly
            # rather than emitting an update that is guaranteed to fail.
            plan.warnings.append(
                f"{spec.dataset_id} already exists in location {observed.location!r} but the "
                f"blueprint asks for {desired.location!r}. A dataset's location cannot be "
                "changed — rename the environment or delete the dataset by hand to fix this."
            )
            plan.actions.append(
                Action(kind=ActionKind.NO_CHANGE, dataset_id=spec.dataset_id, desired=desired)
            )
            continue

        merged = _merge_onto_observed(observed, desired)
        reasons = _differences(observed, merged)
        if reasons:
            plan.actions.append(
                Action(
                    kind=ActionKind.UPDATE_DATASET,
                    dataset_id=spec.dataset_id,
                    reasons=reasons,
                    desired=merged,
                )
            )
        else:
            plan.actions.append(
                Action(kind=ActionKind.NO_CHANGE, dataset_id=spec.dataset_id, desired=merged)
            )

    return plan


def apply_plan(gateway: BigQueryGateway, plan: Plan, dry_run: bool = True) -> list[str]:
    """Execute a plan, returning one log line per step.

    ``dry_run`` defaults to ``True``: writing to a client's Google Cloud project is the kind
    of thing that should require saying so out loud.
    """
    log: list[str] = []
    for action in plan.actions:
        if not action.is_change or action.desired is None:
            continue

        if dry_run:
            log.append(f"[dry-run] would {action.kind.value}: {action.dataset_id}")
            continue

        if action.kind is ActionKind.CREATE_DATASET:
            gateway.create_dataset(action.desired)
            log.append(f"created dataset {action.dataset_id}")
        elif action.kind is ActionKind.UPDATE_DATASET:
            gateway.update_dataset(action.desired)
            log.append(f"updated dataset {action.dataset_id}")

    if not log:
        log.append("nothing to do — the project already matches the blueprint")
    return log


# ---- internals -----------------------------------------------------------------------


def _spec_to_state(spec: DatasetSpec) -> DatasetState:
    return DatasetState(
        dataset_id=spec.dataset_id,
        location=spec.location,
        friendly_name=spec.friendly_name,
        description=spec.description,
        labels=dict(spec.labels),
        default_table_expiration_ms=spec.default_table_expiration_ms,
        access_entries=[grant.as_entry() for grant in spec.grants],
    )


def _merge_onto_observed(observed: DatasetState, desired: DatasetState) -> DatasetState:
    """Produce the state to write: desired fields, but additive on labels and access.

    Access entries and labels the tool did not create are preserved. BigQuery seeds every
    new dataset with an OWNER entry for its creator, and clobbering that would lock the
    operator out of the dataset they just made.
    """
    labels = {**observed.labels, **desired.labels}

    entries = list(observed.access_entries)
    for entry in desired.access_entries:
        if entry not in entries:
            entries.append(entry)

    return DatasetState(
        dataset_id=desired.dataset_id,
        location=observed.location or desired.location,
        friendly_name=desired.friendly_name,
        description=desired.description,
        labels=labels,
        default_table_expiration_ms=desired.default_table_expiration_ms,
        access_entries=entries,
    )


def _differences(observed: DatasetState, desired: DatasetState) -> list[str]:
    """Human-readable reasons the observed state does not match the desired state."""
    reasons: list[str] = []

    if observed.friendly_name != desired.friendly_name:
        reasons.append(f"friendly name {observed.friendly_name!r} → {desired.friendly_name!r}")
    if observed.description != desired.description:
        reasons.append("description differs")
    if observed.labels != desired.labels:
        added = {k: v for k, v in desired.labels.items() if observed.labels.get(k) != v}
        reasons.append(f"labels to set: {', '.join(f'{k}={v}' for k, v in sorted(added.items()))}")
    if observed.default_table_expiration_ms != desired.default_table_expiration_ms:
        reasons.append(
            f"default table expiration {observed.default_table_expiration_ms} → "
            f"{desired.default_table_expiration_ms}"
        )
    new_entries = [e for e in desired.access_entries if e not in observed.access_entries]
    if new_entries:
        reasons.append(f"{len(new_entries)} access entry/entries to add")

    return reasons
