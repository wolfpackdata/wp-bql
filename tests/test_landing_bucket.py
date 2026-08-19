"""The Cloud Storage landing bucket — naming, resolution, planning and applying.

The bucket is the only copy of the files a client sends, so most of what is pinned here is
about what `bql` must *not* do to it: never delete it, never drop a binding or a lifecycle
rule somebody else added, and never leave it in a state where its contents could be public.
"""

from __future__ import annotations

import pytest

from bqlooker.blueprint import Blueprint, LandingBucket, LifecycleRule
from bqlooker.environment import Environment
from bqlooker.errors import BqlError, NamingError
from bqlooker.gcp.gateway import BucketState
from bqlooker.gcp.memory import InMemoryBigQueryGateway, InMemoryStorageGateway
from bqlooker.naming import bucket_name, validate_bucket_name
from bqlooker.plan import ActionKind, apply_plan, build_plan


@pytest.fixture
def storage(environment: Environment) -> InMemoryStorageGateway:
    return InMemoryStorageGateway(project_id=environment.project_id)


# ---- naming ---------------------------------------------------------------------------


def test_bucket_name_leads_with_the_project_id() -> None:
    """Bucket names share one global namespace with every other Google Cloud customer, so
    `acme-landing` is almost certainly taken. The project id is itself globally unique."""
    assert bucket_name("acme-analytics-4821", "acme", "landing") == (
        "acme-analytics-4821-acme-landing"
    )


def test_bucket_name_converts_slug_underscores_to_hyphens() -> None:
    """A slug is shaped for BigQuery dataset ids, where hyphens are illegal. Bucket names are
    the exact opposite case, so the same slug has to be translated rather than rejected."""
    assert bucket_name("proj-1234", "acme_q3", "landing") == "proj-1234-acme-q3-landing"


def test_an_over_long_bucket_name_is_rejected_with_a_usable_message() -> None:
    with pytest.raises(NamingError) as caught:
        bucket_name("a" * 30, "b" * 30, "landing")
    assert "63" in str(caught.value)
    assert "Shorten the environment slug" in str(caught.value)


@pytest.mark.parametrize(
    "candidate",
    [
        "ab",  # too short
        "Acme-Landing",  # uppercase
        "-acme-landing",  # leading hyphen
        "acme-landing-",  # trailing hyphen
        "acme_landing",  # underscore
        "acme.landing",  # dot: needs domain verification
        "googacme-landing",  # reserved prefix
        "my-google-landing",  # reserved substring
    ],
)
def test_invalid_bucket_names_are_rejected(candidate: str) -> None:
    with pytest.raises(NamingError):
        validate_bucket_name(candidate)


# ---- blueprint ------------------------------------------------------------------------


def test_the_standard_blueprint_declares_a_landing_bucket(standard_blueprint: Blueprint) -> None:
    assert standard_blueprint.landing_bucket is not None
    assert standard_blueprint.landing_bucket.name_suffix == "landing"


def test_the_standard_blueprint_never_deletes_client_files(
    standard_blueprint: Blueprint,
) -> None:
    """The bucket holds the only copy of what a client sent. Tiering it down is free money;
    deleting it destroys the audit trail the product's central claim rests on."""
    bucket = standard_blueprint.landing_bucket
    assert bucket is not None
    assert bucket.deletes_objects is False


def test_the_standard_blueprint_ships_with_no_hardcoded_bucket_grants(
    standard_blueprint: Blueprint,
) -> None:
    """Same rule the dataset grants follow: this file is in a repository, and a real
    principal committed here is one copy-paste from granting a stranger a client's raw data."""
    assert standard_blueprint.landing_bucket is not None
    assert standard_blueprint.landing_bucket.grants == []


def test_a_set_storage_class_rule_must_name_a_storage_class() -> None:
    with pytest.raises(ValueError, match="must name a storage_class"):
        LifecycleRule(action="SetStorageClass", age_days=30)


def test_a_delete_rule_cannot_name_a_storage_class() -> None:
    with pytest.raises(ValueError, match="cannot name a storage_class"):
        LifecycleRule(action="Delete", age_days=30, storage_class="NEARLINE")


def test_a_name_suffix_that_is_illegal_in_a_bucket_name_is_rejected_at_load() -> None:
    """Better here than as a 400 from the API after the datasets already exist."""
    with pytest.raises(ValueError, match="not usable in a bucket name"):
        LandingBucket(name_suffix="Landing_Zone")


# ---- resolution -----------------------------------------------------------------------


def test_desired_bucket_is_none_when_the_blueprint_declares_none(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    bare = standard_blueprint.model_copy(update={"landing_bucket": None})
    assert environment.desired_bucket(bare) is None


def test_the_bucket_carries_the_same_engagement_labels_as_the_datasets(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    """Storage and query cost landing under different labels is how a per-client cost figure
    quietly becomes wrong."""
    spec = environment.desired_bucket(standard_blueprint)
    assert spec is not None
    datasets = environment.desired_datasets(standard_blueprint)
    for key in ("managed-by", "blueprint", "environment", "client"):
        assert spec.labels[key] == datasets[0].labels[key]
    assert spec.labels["resource"] == "landing-bucket"


def test_client_work_gets_read_only_bucket_access(standard_blueprint: Blueprint) -> None:
    """Client work starts read-only on the datasets; the bucket follows the same rule, so the
    two cannot drift. objectViewer can see what arrived and not alter the audit trail."""
    client_env = Environment(
        slug="acme",
        display_name="Acme",
        project_id="acme-analytics-4821",
        consultant_email="ry@wolfstrategyllc.com",
        consultant_role="READER",
    )
    spec = client_env.desired_bucket(standard_blueprint)
    assert spec is not None
    assert spec.iam_bindings == {"roles/storage.objectViewer": ["user:ry@wolfstrategyllc.com"]}


def test_internal_work_gets_write_access(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    spec = environment.desired_bucket(standard_blueprint)
    assert spec is not None
    assert spec.iam_bindings == {"roles/storage.objectAdmin": ["user:ry@wolfstrategyllc.com"]}


def test_lifecycle_rules_render_in_the_shape_the_api_expects(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    spec = environment.desired_bucket(standard_blueprint)
    assert spec is not None
    assert spec.lifecycle_rules[0] == {
        "action": {"type": "SetStorageClass", "storageClass": "NEARLINE"},
        "condition": {"age": 90},
    }


# ---- planning -------------------------------------------------------------------------


def test_an_empty_project_plans_the_bucket_alongside_the_datasets(
    gateway: InMemoryBigQueryGateway,
    storage: InMemoryStorageGateway,
    environment: Environment,
    standard_blueprint: Blueprint,
) -> None:
    plan = build_plan(gateway, environment, standard_blueprint, storage=storage)
    creates = [a for a in plan.actions if a.kind is ActionKind.CREATE_BUCKET]
    assert [a.target for a in creates] == ["acme-analytics-4821-acme-landing"]


def test_a_plan_built_without_a_storage_gateway_warns_rather_than_omitting_the_bucket(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    """Silently dropping the most security-sensitive resource in the environment is the one
    outcome worse than failing."""
    plan = build_plan(gateway, environment, standard_blueprint)
    assert not [a for a in plan.actions if a.kind is ActionKind.CREATE_BUCKET]
    assert any("landing bucket" in warning for warning in plan.warnings)


def test_a_blueprint_that_deletes_client_files_is_never_quiet_about_it(
    gateway: InMemoryBigQueryGateway,
    storage: InMemoryStorageGateway,
    environment: Environment,
    standard_blueprint: Blueprint,
) -> None:
    deleting = standard_blueprint.model_copy(
        update={
            "landing_bucket": LandingBucket(lifecycle=[LifecycleRule(action="Delete", age_days=30)])
        }
    )
    plan = build_plan(gateway, environment, deleting, storage=storage)
    assert any("DELETES client files" in warning for warning in plan.warnings)


def test_applying_twice_changes_nothing_the_second_time(
    gateway: InMemoryBigQueryGateway,
    storage: InMemoryStorageGateway,
    environment: Environment,
    standard_blueprint: Blueprint,
) -> None:
    first = build_plan(gateway, environment, standard_blueprint, storage=storage)
    apply_plan(gateway, first, dry_run=False, storage=storage)

    second = build_plan(gateway, environment, standard_blueprint, storage=storage)
    assert second.is_empty


def test_a_bucket_left_public_is_reported_as_a_security_reason_and_corrected(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    """Someone turning off public access prevention in the console is exactly the drift worth
    correcting, and exactly the drift worth naming loudly in the plan."""
    name = "acme-analytics-4821-acme-landing"
    storage = InMemoryStorageGateway(
        project_id=environment.project_id,
        buckets={
            name: BucketState(
                name=name,
                location="US",
                public_access_prevention="inherited",
                versioning_enabled=False,
                uniform_bucket_level_access=False,
            )
        },
    )

    plan = build_plan(gateway, environment, standard_blueprint, storage=storage)
    action = next(a for a in plan.actions if a.target == name)
    assert action.kind is ActionKind.UPDATE_BUCKET
    assert action.reasons[0].startswith("SECURITY:")
    assert sum(1 for reason in action.reasons if reason.startswith("SECURITY:")) == 3

    apply_plan(gateway, plan, dry_run=False, storage=storage)
    corrected = storage.get_bucket(name)
    assert corrected is not None
    assert corrected.is_secure


def test_apply_preserves_bindings_labels_and_lifecycle_rules_it_did_not_create(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    """The guest rule, on the resource where it matters most."""
    name = "acme-analytics-4821-acme-landing"
    storage = InMemoryStorageGateway(
        project_id=environment.project_id,
        buckets={
            name: BucketState(
                name=name,
                location="US",
                labels={"cost-center": "finance-ops"},
                lifecycle_rules=[{"action": {"type": "Delete"}, "condition": {"age": 3650}}],
                iam_bindings={"roles/storage.objectViewer": ["user:auditor@acme.example"]},
            )
        },
    )

    plan = build_plan(gateway, environment, standard_blueprint, storage=storage)
    apply_plan(gateway, plan, dry_run=False, storage=storage)

    after = storage.get_bucket(name)
    assert after is not None
    assert after.labels["cost-center"] == "finance-ops"
    assert {"action": {"type": "Delete"}, "condition": {"age": 3650}} in after.lifecycle_rules
    assert "user:auditor@acme.example" in after.iam_bindings["roles/storage.objectViewer"]
    assert "user:ry@wolfstrategyllc.com" in after.iam_bindings["roles/storage.objectAdmin"]


def test_an_incompatible_bucket_location_warns_instead_of_planning_an_impossible_update(
    gateway: InMemoryBigQueryGateway, environment: Environment, standard_blueprint: Blueprint
) -> None:
    """A bucket in EU with datasets in US is not a warning about tidiness — it is an
    environment that can never ingest anything, and neither location can be changed."""
    name = "acme-analytics-4821-acme-landing"
    storage = InMemoryStorageGateway(
        project_id=environment.project_id,
        buckets={name: BucketState(name=name, location="EU")},
    )

    plan = build_plan(gateway, environment, standard_blueprint, storage=storage)
    action = next(a for a in plan.actions if a.target == name)
    assert action.kind is ActionKind.NO_CHANGE
    assert any("cannot be changed" in warning for warning in plan.warnings)


def test_a_dry_run_writes_no_bucket(
    gateway: InMemoryBigQueryGateway,
    storage: InMemoryStorageGateway,
    environment: Environment,
    standard_blueprint: Blueprint,
) -> None:
    plan = build_plan(gateway, environment, standard_blueprint, storage=storage)
    apply_plan(gateway, plan, dry_run=True, storage=storage)
    assert storage.get_bucket("acme-analytics-4821-acme-landing") is None


def test_applying_a_bucket_plan_without_a_storage_gateway_fails_loudly(
    gateway: InMemoryBigQueryGateway,
    storage: InMemoryStorageGateway,
    environment: Environment,
    standard_blueprint: Blueprint,
) -> None:
    """Better a clear error than a run that reports success while creating nothing."""
    plan = build_plan(gateway, environment, standard_blueprint, storage=storage)
    with pytest.raises(BqlError, match="no Cloud Storage gateway"):
        apply_plan(gateway, plan, dry_run=False)


def test_nothing_in_the_apply_path_can_delete_a_bucket() -> None:
    """Not a behavioural test but a structural one: the storage gateway protocol has no
    delete method at all, so no future plan action can grow one by accident."""
    from bqlooker.gcp import storage as real_storage

    assert not [name for name in dir(real_storage.StorageGateway) if "delete" in name.lower()]
    assert not [name for name in dir(InMemoryStorageGateway) if "delete" in name.lower()]
