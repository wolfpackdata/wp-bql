"""Pre-flight checks.

Provisioning is a sequence of API calls that can fail halfway. A half-provisioned
environment is worse than none, because the operator now has to work out which of four
datasets exist and whether the access entries landed. These checks front-load the failures
that are cheap to detect: missing permissions, an impossible location, a name that BigQuery
will reject.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .blueprint import Blueprint
from .environment import Environment
from .errors import NamingError
from .gcp.gateway import BigQueryGateway
from .naming import validate_dataset_id, validate_labels

# The permissions an apply actually needs. Checked as a set so the operator sees every
# missing one at once rather than discovering them one failed run at a time.
REQUIRED_PERMISSIONS = [
    "bigquery.datasets.create",
    "bigquery.datasets.get",
    "bigquery.datasets.update",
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
) -> PreflightReport:
    """Run every check that can be run without mutating anything."""
    blueprint = blueprint or environment.load_blueprint()
    checks: list[Check] = [
        _check_names(environment, blueprint),
        _check_labels(environment, blueprint),
        _check_grants_have_members(environment, blueprint),
        _check_permissions(gateway),
        _check_location_collisions(gateway, environment, blueprint),
    ]
    return PreflightReport(checks=checks)


def _check_names(environment: Environment, blueprint: Blueprint) -> Check:
    try:
        for spec in environment.desired_datasets(blueprint):
            validate_dataset_id(spec.dataset_id)
    except NamingError as exc:
        return Check("dataset names", Severity.FAIL, str(exc))
    count = len(blueprint.layers)
    return Check("dataset names", Severity.OK, f"{count} dataset id(s) are valid for BigQuery")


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
