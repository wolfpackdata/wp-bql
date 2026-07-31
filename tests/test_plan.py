from __future__ import annotations

from bqlooker.blueprint import Blueprint
from bqlooker.environment import Environment
from bqlooker.gcp.gateway import DatasetState
from bqlooker.gcp.memory import InMemoryBigQueryGateway
from bqlooker.plan import ActionKind, apply_plan, build_plan


def test_an_empty_project_plans_one_create_per_layer(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    plan = build_plan(gateway, environment, standard_blueprint)
    assert len(plan.changes) == 4
    assert all(action.kind is ActionKind.CREATE_DATASET for action in plan.changes)


def test_dry_run_changes_nothing(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    plan = build_plan(gateway, environment, standard_blueprint)
    log = apply_plan(gateway, plan, dry_run=True)

    assert gateway.list_datasets() == []
    assert all(line.startswith("[dry-run]") for line in log)


def test_apply_creates_the_datasets(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    apply_plan(gateway, build_plan(gateway, environment, standard_blueprint), dry_run=False)
    assert gateway.list_datasets() == [
        "acme_intermediate",
        "acme_marts",
        "acme_raw",
        "acme_staging",
    ]


def test_apply_is_idempotent(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    # The property that matters most: running the tool twice must not be a second change.
    apply_plan(gateway, build_plan(gateway, environment, standard_blueprint), dry_run=False)
    second = build_plan(gateway, environment, standard_blueprint)

    assert second.is_empty
    assert apply_plan(gateway, second, dry_run=False) == [
        "nothing to do — the project already matches the blueprint"
    ]


def test_a_drifted_description_plans_an_update(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    apply_plan(gateway, build_plan(gateway, environment, standard_blueprint), dry_run=False)

    drifted = gateway.get_dataset("acme_raw")
    assert drifted is not None
    drifted.description = "someone edited this in the console"
    gateway.update_dataset(drifted)

    plan = build_plan(gateway, environment, standard_blueprint)
    updates = [a for a in plan.changes if a.kind is ActionKind.UPDATE_DATASET]
    assert [a.dataset_id for a in updates] == ["acme_raw"]
    assert "description differs" in updates[0].reasons


def test_apply_preserves_access_entries_it_did_not_create(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    # BigQuery seeds every new dataset with an OWNER entry for its creator. Clobbering that
    # locks the operator out of the dataset they just made.
    pre_existing = {"role": "OWNER", "userByEmail": "someone-else@example.com"}
    gateway.create_dataset(
        DatasetState(
            dataset_id="acme_raw",
            location="US",
            access_entries=[pre_existing],
        )
    )

    apply_plan(gateway, build_plan(gateway, environment, standard_blueprint), dry_run=False)

    after = gateway.get_dataset("acme_raw")
    assert after is not None
    assert pre_existing in after.access_entries
    assert any(
        entry.get("userByEmail") == environment.consultant_email for entry in after.access_entries
    )


def test_apply_preserves_labels_it_did_not_create(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    gateway.create_dataset(
        DatasetState(dataset_id="acme_raw", location="US", labels={"cost-center": "ops"})
    )
    apply_plan(gateway, build_plan(gateway, environment, standard_blueprint), dry_run=False)

    after = gateway.get_dataset("acme_raw")
    assert after is not None
    assert after.labels["cost-center"] == "ops"
    assert after.labels["layer"] == "raw"


def test_a_location_mismatch_warns_instead_of_planning_an_impossible_update(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    # Dataset location is immutable, so an update here would be guaranteed to fail at apply
    # time. The plan must say so up front instead.
    gateway.create_dataset(DatasetState(dataset_id="acme_raw", location="EU"))

    plan = build_plan(gateway, environment, standard_blueprint)

    assert any("cannot be changed" in warning for warning in plan.warnings)
    raw_action = next(a for a in plan.actions if a.dataset_id == "acme_raw")
    assert raw_action.kind is ActionKind.NO_CHANGE


def test_plan_never_deletes_a_dataset_the_blueprint_does_not_mention(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    gateway.create_dataset(DatasetState(dataset_id="someone_elses_data", location="US"))
    apply_plan(gateway, build_plan(gateway, environment, standard_blueprint), dry_run=False)
    assert "someone_elses_data" in gateway.list_datasets()


def test_summary_counts_creates_updates_and_no_changes(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    plan = build_plan(gateway, environment, standard_blueprint)
    assert plan.summary() == "4 to create, 0 to update, 0 already correct"
