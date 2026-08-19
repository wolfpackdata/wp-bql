from __future__ import annotations

from bqlooker.blueprint import Blueprint
from bqlooker.environment import Environment
from bqlooker.gcp.gateway import BucketState, DatasetState
from bqlooker.gcp.memory import InMemoryBigQueryGateway, InMemoryStorageGateway
from bqlooker.preflight import (
    REQUIRED_PERMISSIONS,
    REQUIRED_STORAGE_PERMISSIONS,
    Severity,
    run_preflight,
)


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


# ---- the landing bucket ---------------------------------------------------------------


def test_a_healthy_environment_with_a_storage_gateway_passes_cleanly(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    storage = InMemoryStorageGateway(project_id=environment.project_id)
    report = run_preflight(gateway, environment, standard_blueprint, storage=storage)

    assert report.ok
    assert report.warnings == []
    assert {"storage permissions", "landing bucket"} <= {c.name for c in report.checks}


def test_missing_storage_permissions_fail_and_name_every_missing_one(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    """Same set-based shape as the BigQuery probe: every gap in one run, not one per failed
    apply."""
    storage = InMemoryStorageGateway(
        project_id=environment.project_id, granted_permissions={"storage.buckets.get"}
    )
    report = run_preflight(gateway, environment, standard_blueprint, storage=storage)

    assert not report.ok
    detail = next(c.detail for c in report.failures if c.name == "storage permissions")
    for permission in set(REQUIRED_STORAGE_PERMISSIONS) - {"storage.buckets.get"}:
        assert permission in detail


def test_an_incompatible_bucket_location_fails_preflight(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    """The failure this whole check exists for: neither location can be changed afterwards,
    so it has to be caught before either resource is created."""
    storage = InMemoryStorageGateway(
        project_id=environment.project_id,
        buckets={
            "acme-analytics-4821-acme-landing": BucketState(
                name="acme-analytics-4821-acme-landing", location="EU"
            )
        },
    )
    report = run_preflight(gateway, environment, standard_blueprint, storage=storage)

    assert not report.ok
    detail = next(c.detail for c in report.failures if c.name == "landing bucket")
    assert "a load job across those locations fails" in detail


def test_a_regional_bucket_inside_the_datasets_multi_region_is_accepted(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    """`us-central1` is inside the `US` multi-region, so a load job works. Flagging it would
    send the operator off to rebuild a bucket that is already fine."""
    storage = InMemoryStorageGateway(
        project_id=environment.project_id,
        buckets={
            "acme-analytics-4821-acme-landing": BucketState(
                name="acme-analytics-4821-acme-landing", location="us-central1"
            )
        },
    )
    report = run_preflight(gateway, environment, standard_blueprint, storage=storage)
    assert report.ok


def test_an_existing_insecure_bucket_warns_and_says_apply_will_fix_it(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    storage = InMemoryStorageGateway(
        project_id=environment.project_id,
        buckets={
            "acme-analytics-4821-acme-landing": BucketState(
                name="acme-analytics-4821-acme-landing",
                location="US",
                public_access_prevention="inherited",
            )
        },
    )
    report = run_preflight(gateway, environment, standard_blueprint, storage=storage)

    assert report.ok  # correctable, so it does not block
    detail = next(c.detail for c in report.warnings if c.name == "landing bucket")
    assert "public access prevention" in detail
    assert "Apply will correct this" in detail


def test_preflight_without_a_storage_gateway_warns_rather_than_passing_silently(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    """A green pre-flight that never looked at the bucket is worse than a noisy one."""
    report = run_preflight(gateway, environment, standard_blueprint)

    assert report.ok
    names = {c.name for c in report.warnings}
    assert {"storage permissions", "landing bucket"} <= names


def test_a_bucket_name_too_long_for_cloud_storage_fails_the_name_check(
    gateway: InMemoryBigQueryGateway, standard_blueprint: Blueprint
) -> None:
    """The dataset ids are fine at this length — BigQuery allows 1024 characters. Cloud
    Storage allows 63, so the same environment is valid for one service and not the other."""
    env = Environment(
        slug="a_very_long_environment_slug_indeed",
        display_name="Long",
        project_id="a-fairly-long-project-id-here",
    )
    report = run_preflight(
        InMemoryBigQueryGateway(project_id=env.project_id),
        env,
        standard_blueprint,
        storage=InMemoryStorageGateway(project_id=env.project_id),
    )

    assert not report.ok
    detail = next(c.detail for c in report.failures if c.name == "resource names")
    assert "Cloud Storage requires 3-63" in detail


def test_an_unverifiable_storage_permission_check_warns_rather_than_blocking(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    class Unverifiable(InMemoryStorageGateway):
        def check_permissions(self, permissions: list[str]) -> set[str]:
            raise RuntimeError("caller lacks resourcemanager.projects.getIamPolicy")

    report = run_preflight(
        gateway,
        environment,
        standard_blueprint,
        storage=Unverifiable(project_id=environment.project_id),
    )

    assert report.ok
    assert any(
        c.name == "storage permissions" and c.severity is Severity.WARN for c in report.checks
    )


def test_no_bucket_checks_run_when_the_blueprint_declares_no_bucket(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    bare = standard_blueprint.model_copy(update={"landing_bucket": None})
    report = run_preflight(gateway, environment, bare)

    assert report.ok
    assert "landing bucket" not in {c.name for c in report.checks}
