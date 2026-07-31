from __future__ import annotations

import pytest

from bqlooker.blueprint import Blueprint
from bqlooker.config import Settings
from bqlooker.environment import Environment
from bqlooker.errors import ConfigError


def test_desired_datasets_are_prefixed_by_the_slug(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    ids = [spec.dataset_id for spec in environment.desired_datasets(standard_blueprint)]
    assert ids == ["acme_raw", "acme_staging", "acme_intermediate", "acme_marts"]


def test_labels_carry_environment_layer_and_client(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    raw = environment.desired_datasets(standard_blueprint)[0]
    assert raw.labels["environment"] == "acme"
    assert raw.labels["layer"] == "raw"
    assert raw.labels["client"] == "acme-corp"
    assert raw.labels["managed-by"] == "bqlooker"


def test_the_plain_language_alias_is_labelled_where_the_vocabulary_differs(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    # The keys are dbt's, which are standard but not self-explanatory. The alias label keeps
    # a console dataset list readable to someone who has never used dbt.
    by_layer = {spec.layer_key: spec for spec in environment.desired_datasets(standard_blueprint)}
    assert by_layer["marts"].labels["layer-alias"] == "analysis"
    assert by_layer["intermediate"].labels["layer-alias"] == "clean"
    # ...and is absent where the two vocabularies agree, rather than echoing the key.
    assert "layer-alias" not in by_layer["raw"].labels
    assert "layer-alias" not in by_layer["staging"].labels


def test_client_label_is_omitted_for_an_internal_environment(
    standard_blueprint: Blueprint,
) -> None:
    internal = Environment(
        slug="wolfpack", display_name="Wolfpack Internal", project_id="wp-analytics-1"
    )
    raw = internal.desired_datasets(standard_blueprint)[0]
    assert "client" not in raw.labels


def test_table_expiration_converts_days_to_milliseconds(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    staging = next(
        spec
        for spec in environment.desired_datasets(standard_blueprint)
        if spec.layer_key == "staging"
    )
    assert staging.default_table_expiration_days == 90
    assert staging.default_table_expiration_ms == 90 * 24 * 60 * 60 * 1000


def test_no_expiration_stays_none(environment: Environment, standard_blueprint: Blueprint) -> None:
    raw = environment.desired_datasets(standard_blueprint)[0]
    assert raw.default_table_expiration_ms is None


def test_extra_grants_apply_to_every_layer(standard_blueprint: Blueprint) -> None:
    env = Environment(
        slug="acme",
        display_name="Acme",
        project_id="acme-analytics-4821",
        extra_grants=[
            {"role": "READER", "kind": "userByEmail", "member": "ry@wolfstrategyllc.com"}
        ],
    )
    for spec in env.desired_datasets(standard_blueprint):
        assert any(grant.member == "ry@wolfstrategyllc.com" for grant in spec.grants)


def test_consultant_email_grants_access_on_every_layer(
    environment: Environment, standard_blueprint: Blueprint
) -> None:
    # Otherwise the field is decorative and the failure only surfaces when the consultant
    # cannot open the dataset they were told they had access to.
    for spec in environment.desired_datasets(standard_blueprint):
        assert any(grant.member == environment.consultant_email for grant in spec.grants)


def test_the_consultant_role_is_configurable(standard_blueprint: Blueprint) -> None:
    env = Environment(
        slug="acme",
        display_name="Acme",
        project_id="acme-analytics-4821",
        consultant_email="ry@wolfstrategyllc.com",
        consultant_role="READER",
    )
    raw = env.desired_datasets(standard_blueprint)[0]
    assert [grant.role for grant in raw.grants] == ["READER"]


def test_no_consultant_email_means_no_derived_grant(standard_blueprint: Blueprint) -> None:
    env = Environment(slug="acme", display_name="Acme", project_id="acme-analytics-4821")
    assert env.consultant_grants() == []
    assert env.desired_datasets(standard_blueprint)[0].grants == []


def test_an_invalid_slug_is_rejected_at_construction() -> None:
    with pytest.raises(Exception, match="slug"):
        Environment(slug="Not A Slug", display_name="x", project_id="project-1234")


def test_save_and_load_round_trips(settings: Settings, environment: Environment) -> None:
    environment.save(settings)
    loaded = Environment.load(settings, "acme")
    assert loaded.project_id == environment.project_id
    assert loaded.client_name == "Acme Corp"


def test_save_stamps_created_at_once(settings: Settings, environment: Environment) -> None:
    environment.save(settings)
    first = Environment.load(settings, "acme").created_at
    assert first

    reloaded = Environment.load(settings, "acme")
    reloaded.save(settings)
    assert Environment.load(settings, "acme").created_at == first


def test_loading_an_unknown_environment_lists_what_exists(
    settings: Settings, environment: Environment
) -> None:
    environment.save(settings)
    with pytest.raises(ConfigError, match="acme"):
        Environment.load(settings, "nope")


def test_listing_is_empty_before_anything_is_saved(settings: Settings) -> None:
    assert Environment.list_all(settings) == []
    assert Environment.list_slugs(settings) == []


def test_a_corrupt_environment_file_reports_the_path(
    settings: Settings, environment: Environment
) -> None:
    environment.save(settings)
    environment.path_in(settings).write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid JSON"):
        Environment.load(settings, "acme")
