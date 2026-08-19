"""Pre-flight checks.

Provisioning is a sequence of API calls that can fail halfway. A half-provisioned
environment is worse than none, because the operator now has to work out which of four
datasets exist and whether the access entries landed. These checks front-load the failures
that are cheap to detect: missing permissions, an impossible location, a name that BigQuery
or Cloud Storage will reject.

Permissions are probed as a *set* rather than one at a time, so an operator sees every gap in
one run instead of discovering them one failed apply at a time. That applies to both
services: the landing bucket is covered here, not left to surface as a 403 partway through.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .blueprint import Blueprint
from .environment import BucketSpec, Environment
from .errors import NamingError
from .gcp.gateway import BigQueryGateway, StorageGateway, locations_compatible
from .naming import validate_dataset_id, validate_labels

# The permissions an apply actually needs. Checked as a set so the operator sees every
# missing one at once rather than discovering them one failed run at a time.
REQUIRED_PERMISSIONS = [
    "bigquery.datasets.create",
    "bigquery.datasets.get",
    "bigquery.datasets.update",
]

# The Cloud Storage half, probed the same way and for the same reason. Without these, a
# storage problem surfaces as a 403 partway through an apply — after some of the datasets
# already exist — rather than as a clean pre-flight failure before anything was touched.
REQUIRED_STORAGE_PERMISSIONS = [
    "storage.buckets.create",
    "storage.buckets.get",
    "storage.buckets.update",
    "storage.buckets.getIamPolicy",
    "storage.buckets.setIamPolicy",
]


class Severity(StrEnum):
    OK = "ok"
    WARN = "warn"
    FAIL = "fail"


@dataclass
class Check:
    """The outcome of one pre-flight check."""

    name: str
    severity: Severity
    detail: str

    @property
    def passed(self) -> bool:
        return self.severity is not Severity.FAIL


@dataclass
class PreflightReport:
    """All check outcomes for one environment."""

    checks: list[Check]

    @property
    def ok(self) -> bool:
        return all(check.passed for check in self.checks)

    @property
    def failures(self) -> list[Check]:
        return [check for check in self.checks if check.severity is Severity.FAIL]

    @property
    def warnings(self) -> list[Check]:
        return [check for check in self.checks if check.severity is Severity.WARN]


def run_preflight(
    gateway: BigQueryGateway,
    environment: Environment,
    blueprint: Blueprint | None = None,
    storage: StorageGateway | None = None,
) -> PreflightReport:
    """Run every check that can be run without mutating anything.

    ``storage`` is optional, matching ``build_plan``. When the blueprint declares a landing
    bucket and no storage gateway is given, the bucket checks warn rather than passing
    silently — a green pre-flight that never looked at the bucket is worse than a noisy one.
    """
    blueprint = blueprint or environment.load_blueprint()

    # Resolved once, here, because an invalid bucket name is a naming failure rather than a
    # bucket failure — and because resolving it twice would let the same NamingError escape
    # from the second call after the first had already reported it politely.
    try:
        bucket_spec = environment.desired_bucket(blueprint)
        name_error: NamingError | None = None
    except NamingError as exc:
        bucket_spec, name_error = None, exc

    checks: list[Check] = [
        _check_names(environment, blueprint, name_error),
        _check_labels(environment, blueprint),
        _check_grants_have_members(environment, blueprint),
        _check_permissions(gateway),
        _check_location_collisions(gateway, environment, blueprint),
    ]
    if blueprint.landing_bucket is not None:
        checks.append(_check_storage_permissions(storage))
        if bucket_spec is not None:
            checks.append(_check_bucket(storage, bucket_spec, environment.location))
    return PreflightReport(checks=checks)


def _check_names(
    environment: Environment, blueprint: Blueprint, bucket_name_error: NamingError | None
) -> Check:
    """Dataset ids and, when the blueprint declares one, the bucket name.

    The bucket name belongs here rather than with the other bucket checks because it needs no
    gateway: a name too long or carrying a reserved word is wrong before anyone tries to
    create it. The two services disagree about what is legal — BigQuery allows 1024-character
    dataset ids, Cloud Storage allows 63-character bucket names — so an environment can be
    perfectly valid for one and not the other.
    """
    if bucket_name_error is not None:
        return Check("resource names", Severity.FAIL, str(bucket_name_error))
    try:
        for spec in environment.desired_datasets(blueprint):
            validate_dataset_id(spec.dataset_id)
    except NamingError as exc:
        return Check("resource names", Severity.FAIL, str(exc))
    count = len(blueprint.layers)
    suffix = " and the bucket name is valid for Cloud Storage" if blueprint.landing_bucket else ""
    return Check(
        "resource names", Severity.OK, f"{count} dataset id(s) are valid for BigQuery{suffix}"
    )


def _check_labels(environment: Environment, blueprint: Blueprint) -> Check:
    try:
        for spec in environment.desired_datasets(blueprint):
            validate_labels(spec.labels)
    except NamingError as exc:
        return Check("labels", Severity.FAIL, str(exc))
    return Check("labels", Severity.OK, "all label keys and values are valid")


def _check_grants_have_members(environment: Environment, blueprint: Blueprint) -> Check:
    specs = environment.desired_datasets(blueprint)
    total = sum(len(spec.grants) for spec in specs)
    if total == 0:
        return Check(
            "access grants",
            Severity.WARN,
            "no access grants defined — only the dataset creator will be able to read these "
            "datasets. Set consultant_email on the environment or add grants to the blueprint.",
        )
    return Check("access grants", Severity.OK, f"{total} grant(s) across all layers")


def _check_permissions(gateway: BigQueryGateway) -> Check:
    try:
        held = gateway.check_permissions(list(REQUIRED_PERMISSIONS))
    except Exception as exc:
        return Check(
            "iam permissions",
            Severity.WARN,
            f"could not verify permissions ({exc}); apply may still fail partway through",
        )

    missing = sorted(set(REQUIRED_PERMISSIONS) - held)
    if missing:
        return Check(
            "iam permissions",
            Severity.FAIL,
            f"missing on project {gateway.project_id}: {', '.join(missing)}. "
            "Ask the project owner for the BigQuery Admin role, or a custom role carrying "
            "these permissions.",
        )
    return Check("iam permissions", Severity.OK, f"all {len(REQUIRED_PERMISSIONS)} present")


def _check_location_collisions(
    gateway: BigQueryGateway, environment: Environment, blueprint: Blueprint
) -> Check:
    collisions: list[str] = []
    for spec in environment.desired_datasets(blueprint):
        observed = gateway.get_dataset(spec.dataset_id)
        if observed and observed.location and observed.location.upper() != spec.location.upper():
            collisions.append(f"{spec.dataset_id} is in {observed.location}, want {spec.location}")

    if collisions:
        return Check(
            "dataset locations",
            Severity.FAIL,
            "a dataset's location is immutable: " + "; ".join(collisions),
        )
    return Check(
        "dataset locations", Severity.OK, f"no conflicts with location {environment.location}"
    )


def _check_storage_permissions(storage: StorageGateway | None) -> Check:
    if storage is None:
        return Check(
            "storage permissions",
            Severity.WARN,
            "no Cloud Storage gateway was supplied, so bucket permissions were not checked. "
            "The apply may still fail partway through.",
        )

    try:
        held = storage.check_permissions(list(REQUIRED_STORAGE_PERMISSIONS))
    except Exception as exc:
        return Check(
            "storage permissions",
            Severity.WARN,
            f"could not verify storage permissions ({exc}); apply may still fail partway through",
        )

    missing = sorted(set(REQUIRED_STORAGE_PERMISSIONS) - held)
    if missing:
        return Check(
            "storage permissions",
            Severity.FAIL,
            f"missing on project {storage.project_id}: {', '.join(missing)}. The landing bucket "
            "cannot be created or secured without these. Ask the project owner for "
            "roles/storage.admin on the project, or a custom role carrying them.",
        )
    return Check(
        "storage permissions", Severity.OK, f"all {len(REQUIRED_STORAGE_PERMISSIONS)} present"
    )


def _check_bucket(storage: StorageGateway | None, spec: BucketSpec, dataset_location: str) -> Check:
    """Location compatibility and the enforced protections, on the bucket as it exists today.

    Location is the one that has to be caught before anything exists. A bucket's location is
    fixed at creation exactly as a dataset's is, and a load job across incompatible locations
    fails — so once both resources exist there is no in-place fix, only
    create-co-located-and-copy.
    """
    if storage is None:
        return Check(
            "landing bucket",
            Severity.WARN,
            f"no Cloud Storage gateway was supplied, so {spec.name} was not inspected.",
        )

    try:
        observed = storage.get_bucket(spec.name)
    except Exception as exc:
        return Check("landing bucket", Severity.WARN, f"could not read {spec.name}: {exc}")

    if observed is None:
        return Check(
            "landing bucket",
            Severity.OK,
            f"{spec.name} does not exist yet and will be created in {spec.location}",
        )

    if not locations_compatible(observed.location, dataset_location):
        return Check(
            "landing bucket",
            Severity.FAIL,
            f"{spec.name} is in {observed.location} but the datasets are in "
            f"{dataset_location}, and a load job across those locations fails. Neither "
            "location can be changed after creation — create a co-located bucket and copy the "
            "objects across, or change the environment's location before applying anything.",
        )

    if not observed.is_secure:
        return Check(
            "landing bucket",
            Severity.WARN,
            f"{spec.name} exists with {'; '.join(observed.insecure_settings())}. Apply will "
            "correct this — but until it does, the bucket is not protected as intended.",
        )

    return Check(
        "landing bucket",
        Severity.OK,
        f"{spec.name} exists in {observed.location}, co-located and secured",
    )
