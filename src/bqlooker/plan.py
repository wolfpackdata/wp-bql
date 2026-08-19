"""Plan and apply: diff desired state against observed state, then reconcile.

Every mutation goes through a plan first. Nothing in this module writes to BigQuery unless
it was named in a plan the operator could read — which is the whole point, because the
alternative is a tool that silently rewrites access on a client's data.

The engine is deliberately additive. It creates datasets and buckets and updates the fields
it manages; it never deletes either, and never removes an access entry, label, lifecycle rule
or IAM binding it did not put there. Removing things is a decision a human should make in the
console, with the audit trail that carries. That rule matters most for the landing bucket,
which holds the only copy of the files a client sent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from .blueprint import Blueprint
from .environment import BucketSpec, DatasetSpec, Environment
from .errors import BqlError
from .gcp.gateway import (
    ENFORCED_PUBLIC_ACCESS_PREVENTION,
    ENFORCED_UNIFORM_BUCKET_LEVEL_ACCESS,
    ENFORCED_VERSIONING,
    BigQueryGateway,
    BucketState,
    DatasetState,
    StorageGateway,
)


class ActionKind(StrEnum):
    """What a single plan step does."""

    CREATE_DATASET = "create-dataset"
    UPDATE_DATASET = "update-dataset"
    CREATE_BUCKET = "create-bucket"
    UPDATE_BUCKET = "update-bucket"
    NO_CHANGE = "no-change"


@dataclass
class Action:
    """One step in a plan.

    ``target`` is a dataset id or a bucket name depending on ``kind`` — the plan covers both
    kinds of resource since the landing bucket joined the blueprint.
    """

    kind: ActionKind
    target: str
    reasons: list[str] = field(default_factory=list)
    desired: DatasetState | BucketState | None = None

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
        creating = {ActionKind.CREATE_DATASET, ActionKind.CREATE_BUCKET}
        updating = {ActionKind.UPDATE_DATASET, ActionKind.UPDATE_BUCKET}
        creates = sum(1 for a in self.changes if a.kind in creating)
        updates = sum(1 for a in self.changes if a.kind in updating)
        unchanged = len(self.actions) - len(self.changes)
        return f"{creates} to create, {updates} to update, {unchanged} already correct"


def build_plan(
    gateway: BigQueryGateway,
    environment: Environment,
    blueprint: Blueprint | None = None,
    storage: StorageGateway | None = None,
) -> Plan:
    """Compare the environment's desired state against what the project actually has.

    ``storage`` is optional so a blueprint that declares no landing bucket — or a caller that
    only cares about datasets — needs no Cloud Storage gateway. When the blueprint *does*
    declare a bucket and no storage gateway is supplied, the plan says so as a warning rather
    than silently omitting the most security-sensitive resource in the environment.
    """
    blueprint = blueprint or environment.load_blueprint()
    plan = Plan(project_id=gateway.project_id, environment_slug=environment.slug)

    for spec in environment.desired_datasets(blueprint):
        desired = _spec_to_state(spec)
        observed = gateway.get_dataset(spec.dataset_id)

        if observed is None:
            plan.actions.append(
                Action(
                    kind=ActionKind.CREATE_DATASET,
                    target=spec.dataset_id,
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
                Action(kind=ActionKind.NO_CHANGE, target=spec.dataset_id, desired=desired)
            )
            continue

        merged = _merge_onto_observed(observed, desired)
        reasons = _differences(observed, merged)
        if reasons:
            plan.actions.append(
                Action(
                    kind=ActionKind.UPDATE_DATASET,
                    target=spec.dataset_id,
                    reasons=reasons,
                    desired=merged,
                )
            )
        else:
            plan.actions.append(
                Action(kind=ActionKind.NO_CHANGE, target=spec.dataset_id, desired=merged)
            )

    _plan_bucket(plan, environment, blueprint, storage)
    return plan


def _plan_bucket(
    plan: Plan,
    environment: Environment,
    blueprint: Blueprint,
    storage: StorageGateway | None,
) -> None:
    """Add the landing-bucket actions, if the blueprint declares one."""
    spec = environment.desired_bucket(blueprint)
    if spec is None:
        return

    if storage is None:
        plan.warnings.append(
            f"blueprint {blueprint.name!r} declares a landing bucket ({spec.name}) but this "
            "plan was built without a Cloud Storage gateway, so the bucket is not covered. "
            "Nothing will be provisioned for it."
        )
        return

    bucket = blueprint.landing_bucket
    assert bucket is not None  # desired_bucket() returned a spec, so the blueprint has one

    if spec.deletes_objects:
        # Deleting a delivered file destroys the audit trail the whole product rests on, so
        # it is allowed but never quiet: it is named in the plan the operator reads.
        rules = "; ".join(rule.describe() for rule in bucket.lifecycle)
        plan.warnings.append(
            f"{spec.name} has a lifecycle rule that DELETES client files ({rules}). The bucket "
            "is the only copy of what a client sent — confirm this is intended."
        )

    desired = _bucket_spec_to_state(spec)
    observed = storage.get_bucket(spec.name)

    if observed is None:
        plan.actions.append(
            Action(
                kind=ActionKind.CREATE_BUCKET,
                target=spec.name,
                reasons=[f"does not exist in {plan.project_id}"],
                desired=desired,
            )
        )
        return

    if observed.location and observed.location.upper() != desired.location.upper():
        plan.warnings.append(
            f"{spec.name} already exists in location {observed.location!r} but the blueprint "
            f"asks for {desired.location!r}. A bucket's location cannot be changed, and a load "
            "job from a bucket into a dataset in a different location fails — create a "
            "co-located bucket and copy the objects across."
        )
        plan.actions.append(Action(kind=ActionKind.NO_CHANGE, target=spec.name, desired=desired))
        return

    merged = _merge_bucket_onto_observed(observed, desired)
    reasons = _bucket_differences(observed, merged)
    kind = ActionKind.UPDATE_BUCKET if reasons else ActionKind.NO_CHANGE
    plan.actions.append(Action(kind=kind, target=spec.name, reasons=reasons, desired=merged))


def apply_plan(
    gateway: BigQueryGateway,
    plan: Plan,
    dry_run: bool = True,
    storage: StorageGateway | None = None,
) -> list[str]:
    """Execute a plan, returning one log line per step.

    ``dry_run`` defaults to ``True``: writing to a client's Google Cloud project is the kind
    of thing that should require saying so out loud.
    """
    log: list[str] = []
    for action in plan.actions:
        if not action.is_change or action.desired is None:
            continue

        if dry_run:
            log.append(f"[dry-run] would {action.kind.value}: {action.target}")
            continue

        if action.kind is ActionKind.CREATE_DATASET:
            assert isinstance(action.desired, DatasetState)
            gateway.create_dataset(action.desired)
            log.append(f"created dataset {action.target}")
        elif action.kind is ActionKind.UPDATE_DATASET:
            assert isinstance(action.desired, DatasetState)
            gateway.update_dataset(action.desired)
            log.append(f"updated dataset {action.target}")
        elif action.kind is ActionKind.CREATE_BUCKET:
            if storage is None:
                raise BqlError(
                    f"Plan creates bucket {action.target} but no Cloud Storage gateway was "
                    "supplied to apply_plan()."
                )
            assert isinstance(action.desired, BucketState)
            storage.create_bucket(action.desired)
            log.append(f"created bucket {action.target}")
        elif action.kind is ActionKind.UPDATE_BUCKET:
            if storage is None:
                raise BqlError(
                    f"Plan updates bucket {action.target} but no Cloud Storage gateway was "
                    "supplied to apply_plan()."
                )
            assert isinstance(action.desired, BucketState)
            storage.update_bucket(action.desired)
            log.append(f"updated bucket {action.target}")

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


def _bucket_spec_to_state(spec: BucketSpec) -> BucketState:
    """Build the desired bucket state, with the three protections written unconditionally."""
    return BucketState(
        name=spec.name,
        location=spec.location,
        storage_class=spec.storage_class,
        labels=dict(spec.labels),
        uniform_bucket_level_access=ENFORCED_UNIFORM_BUCKET_LEVEL_ACCESS,
        public_access_prevention=ENFORCED_PUBLIC_ACCESS_PREVENTION,
        versioning_enabled=ENFORCED_VERSIONING,
        lifecycle_rules=[dict(rule) for rule in spec.lifecycle_rules],
        iam_bindings={role: list(members) for role, members in spec.iam_bindings.items()},
    )


def _merge_bucket_onto_observed(observed: BucketState, desired: BucketState) -> BucketState:
    """Desired fields, additive on labels, lifecycle and IAM.

    The same guest rule the datasets follow, and it matters more here: this bucket holds the
    only copy of the client's original files. A label their finance team added, a lifecycle
    rule their storage admin added, and an IAM binding for someone we have never heard of all
    survive an apply. The three enforced protections are the exception — they are re-asserted
    every time, because a bucket that has been made public since the last apply is exactly
    the case worth correcting.
    """
    labels = {**observed.labels, **desired.labels}

    lifecycle = [dict(rule) for rule in observed.lifecycle_rules]
    for rule in desired.lifecycle_rules:
        if rule not in lifecycle:
            lifecycle.append(dict(rule))

    bindings = {role: sorted(members) for role, members in observed.iam_bindings.items()}
    for role, members in desired.iam_bindings.items():
        merged = set(bindings.get(role, [])) | set(members)
        bindings[role] = sorted(merged)

    return BucketState(
        name=desired.name,
        location=observed.location or desired.location,
        storage_class=desired.storage_class,
        labels=labels,
        uniform_bucket_level_access=ENFORCED_UNIFORM_BUCKET_LEVEL_ACCESS,
        public_access_prevention=ENFORCED_PUBLIC_ACCESS_PREVENTION,
        versioning_enabled=ENFORCED_VERSIONING,
        lifecycle_rules=lifecycle,
        iam_bindings=bindings,
    )


def _bucket_differences(observed: BucketState, desired: BucketState) -> list[str]:
    """Human-readable reasons the observed bucket does not match the desired one."""
    reasons: list[str] = []

    if observed.storage_class != desired.storage_class:
        reasons.append(f"storage class {observed.storage_class} → {desired.storage_class}")
    if observed.labels != desired.labels:
        added = {k: v for k, v in desired.labels.items() if observed.labels.get(k) != v}
        reasons.append(f"labels to set: {', '.join(f'{k}={v}' for k, v in sorted(added.items()))}")

    # Listed first in the printed plan when present, because "this bucket is currently
    # public" is not a detail among others.
    for problem in observed.insecure_settings():
        reasons.insert(0, f"SECURITY: {problem} — will be corrected")

    new_rules = [r for r in desired.lifecycle_rules if r not in observed.lifecycle_rules]
    if new_rules:
        reasons.append(f"{len(new_rules)} lifecycle rule(s) to add")

    new_members = sum(
        len(set(members) - set(observed.iam_bindings.get(role, [])))
        for role, members in desired.iam_bindings.items()
    )
    if new_members:
        reasons.append(f"{new_members} IAM member(s) to add")

    return reasons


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
