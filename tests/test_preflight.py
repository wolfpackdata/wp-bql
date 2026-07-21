from __future__ import annotations

from bqlooker.blueprint import Blueprint
from bqlooker.environment import Environment
from bqlooker.gcp.gateway import DatasetState
from bqlooker.gcp.memory import InMemoryBigQueryGateway
from bqlooker.preflight import REQUIRED_PERMISSIONS, Severity, run_preflight


def test_a_healthy_environment_passes(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    report = run_preflight(gateway, environment, standard_blueprint)
    assert report.ok
    assert report.failures == []


def test_missing_permissions_fail_and_name_every_missing_one(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    gateway = InMemoryBigQueryGateway(
        project_id=environment.project_id, granted_permissions={"bigquery.datasets.get"}
    )
    report = run_preflight(gateway, environment, standard_blueprint)

    assert not report.ok
    detail = next(c.detail for c in report.failures if c.name == "iam permissions")
    for permission in set(REQUIRED_PERMISSIONS) - {"bigquery.datasets.get"}:
        assert permission in detail


def test_an_environment_with_no_grants_warns_rather_than_failing(
    standard_blueprint: Blueprint,
) -> None:
    env = Environment(slug="lonely", display_name="Lonely", project_id="lonely-project-1")
    gateway = InMemoryBigQueryGateway(project_id=env.project_id)

    report = run_preflight(gateway, env, standard_blueprint)

    assert report.ok
    assert any(c.name == "access grants" and c.severity is Severity.WARN for c in report.checks)


def test_a_location_collision_fails_preflight(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    gateway.create_dataset(DatasetState(dataset_id="acme_raw", location="EU"))
    report = run_preflight(gateway, environment, standard_blueprint)

    assert not report.ok
    assert any(c.name == "dataset locations" for c in report.failures)


def test_an_unverifiable_permission_check_warns_rather_than_blocking(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    # A consultant working inside a client project often cannot call testIamPermissions on
    # the project itself. That must not stop them applying.
    class Unverifiable(InMemoryBigQueryGateway):
        def check_permissions(self, permissions: list[str]) -> set[str]:
            raise RuntimeError("caller lacks resourcemanager.projects.getIamPolicy")

    report = run_preflight(
        Unverifiable(project_id=environment.project_id), environment, standard_blueprint
    )

    assert report.ok
    assert any(c.name == "iam permissions" and c.severity is Severity.WARN for c in report.checks)
