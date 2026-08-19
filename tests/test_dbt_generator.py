"""Generating a dbt project from an environment.

The assertion that matters most is where models resolve to. `+schema:` is **concatenated**
onto the target's schema by dbt's `generate_schema_name` macro rather than used as the dataset
name, so a generator written against the obvious reading would put every model in
`<slug>_<slug>_staging` — a dataset nobody looks at, with no error anywhere. It is a silent,
total failure, which is why `dbt_project.yml` is pinned with a golden file.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from bqlooker.blueprint import Blueprint
from bqlooker.dbt import generate_project
from bqlooker.dbt.generator import DEFAULT_MAXIMUM_BYTES_BILLED
from bqlooker.environment import Environment
from bqlooker.errors import ConfigError

GOLDEN = Path(__file__).parent / "golden" / "dbt_project.yml"


@pytest.fixture
def project(tmp_path: Path, environment: Environment, standard_blueprint: Blueprint):
    return generate_project(
        environment,
        tmp_path / "dbt",
        standard_blueprint,
        raw_tables=["orders", "customers"],
        impersonate_service_account="bql-acme@acme-analytics-4821.iam.gserviceaccount.com",
    )


# ---- where models land ------------------------------------------------------------------


def test_dbt_project_yml_matches_the_golden_file(project) -> None:
    """Pinned in full. Every line of this file decides where a model ends up, and a diff that
    looks cosmetic is exactly the kind that moves a whole layer into the wrong dataset."""
    assert (project.root / "dbt_project.yml").read_text(encoding="utf-8") == GOLDEN.read_text(
        encoding="utf-8"
    )


def test_the_target_schema_is_the_slug_not_a_dataset_id(project) -> None:
    """The half of the mechanism the golden file cannot explain on its own. dbt appends each
    model's `+schema` to the target's `dataset`, so `acme` + `staging` gives `acme_staging` —
    the id the blueprint reserves. Setting `dataset` to `acme_raw` here would silently produce
    `acme_raw_staging`."""
    profile = yaml.safe_load((project.root / "profiles.yml").read_text(encoding="utf-8"))
    assert profile["acme"]["outputs"]["dev"]["dataset"] == "acme"


def test_each_layer_configures_the_bare_layer_key_as_its_schema(project) -> None:
    config = yaml.safe_load((project.root / "dbt_project.yml").read_text(encoding="utf-8"))
    layers = config["models"]["acme"]
    assert layers["staging"]["+schema"] == "staging"
    assert layers["intermediate"]["+schema"] == "intermediate"
    assert layers["marts"]["+schema"] == "marts"


def test_materializations_follow_the_layer(project) -> None:
    layers = yaml.safe_load((project.root / "dbt_project.yml").read_text(encoding="utf-8"))[
        "models"
    ]["acme"]
    assert layers["staging"]["+materialized"] == "view"
    assert layers["intermediate"]["+materialized"] == "view"
    assert layers["marts"]["+materialized"] == "table"


# ---- keyless by construction ------------------------------------------------------------


def test_the_profile_never_carries_a_key_file(project) -> None:
    """Not merely absent by default — there is no code path that writes one. A key-based
    profile would work, which is exactly why its absence has to be pinned."""
    text = (project.root / "profiles.yml").read_text(encoding="utf-8")
    profile = yaml.safe_load(text)["acme"]["outputs"]["dev"]

    assert "keyfile" not in profile
    assert "keyfile_json" not in profile
    assert profile["method"] == "oauth"


def test_no_generator_code_path_can_emit_a_keyfile() -> None:
    """Structural, for the same reason the signed-URL refusal is: a key-based profile would
    work, so nobody would notice the auth posture had been abandoned.

    Checks whether any string literal in the generator could render a YAML *key* named
    `keyfile` — a line that, after indentation, begins with it. Searching the source for the
    word instead would flag the comment that explains why there is no such field, which is the
    opposite of what this test is for.
    """
    import ast

    import bqlooker.dbt.generator as generator

    tree = ast.parse(Path(generator.__file__).read_text(encoding="utf-8"))
    offenders = [
        line
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        for line in node.value.splitlines()
        if line.lstrip().startswith(("keyfile", "keyfile_json"))
    ]
    assert offenders == []


def test_a_client_owned_project_impersonates(project) -> None:
    profile = yaml.safe_load((project.root / "profiles.yml").read_text(encoding="utf-8"))
    dev = profile["acme"]["outputs"]["dev"]
    assert dev["impersonate_service_account"].startswith("bql-acme@")


def test_our_own_project_needs_no_impersonation(
    tmp_path: Path, environment: Environment, standard_blueprint: Blueprint
) -> None:
    generated = generate_project(environment, tmp_path / "dbt", standard_blueprint)
    profile = yaml.safe_load(generated.profiles_path.read_text(encoding="utf-8"))
    assert "impersonate_service_account" not in profile["acme"]["outputs"]["dev"]


# ---- the guardrails a client-visible tool needs -------------------------------------------


def test_the_profile_caps_bytes_billed(project) -> None:
    """An unbounded generated query against client data is a cost incident. dbt-bigquery has
    the field natively, so the guardrail only had to be chosen, not invented."""
    profile = yaml.safe_load((project.root / "profiles.yml").read_text(encoding="utf-8"))
    assert profile["acme"]["outputs"]["dev"]["maximum_bytes_billed"] == (
        DEFAULT_MAXIMUM_BYTES_BILLED
    )


def test_usage_reporting_is_off(project) -> None:
    """dbt-core bundles snowplow-tracker and phones home by default, which is not a sentence
    worth having to say during a client's security review."""
    config = yaml.safe_load((project.root / "dbt_project.yml").read_text(encoding="utf-8"))
    assert config["flags"]["send_anonymous_usage_stats"] is False


def test_the_gitignore_keeps_the_profile_out_of_version_control(project) -> None:
    assert "profiles.yml" in (project.root / ".gitignore").read_text(encoding="utf-8")


# ---- sources and stubs --------------------------------------------------------------------


def test_sources_point_at_the_raw_dataset_and_declare_each_table(project) -> None:
    sources = yaml.safe_load(
        (project.root / "models" / "staging" / "acme_corp" / "_acme_corp__sources.yml").read_text(
            encoding="utf-8"
        )
    )
    source = sources["sources"][0]
    assert source["schema"] == "acme_raw"
    assert source["database"] == "acme-analytics-4821"
    assert sorted(t["name"] for t in source["tables"]) == ["customers", "orders"]


def test_a_staging_stub_is_generated_one_to_one_with_each_raw_table(project) -> None:
    staging = project.root / "models" / "staging" / "acme_corp"
    assert (staging / "stg_acme_corp__orders.sql").exists()
    assert (staging / "stg_acme_corp__customers.sql").exists()

    body = (staging / "stg_acme_corp__orders.sql").read_text(encoding="utf-8")
    assert "source('acme_corp', 'orders')" in body
    # The rule that makes staging debuggable, stated where someone editing the stub will read
    # it rather than only in a spec they may never open.
    assert "Do NOT join across sources" in body


def test_generating_with_no_raw_tables_still_produces_a_usable_structure(
    tmp_path: Path, environment: Environment, standard_blueprint: Blueprint
) -> None:
    """What `--offline` does, and what a brand-new environment legitimately looks like."""
    generated = generate_project(environment, tmp_path / "dbt", standard_blueprint)
    sources = yaml.safe_load(
        (generated.root / "models" / "staging" / "acme_corp" / "_acme_corp__sources.yml").read_text(
            encoding="utf-8"
        )
    )
    assert sources["sources"][0]["tables"] == []
    assert (generated.root / "models" / "marts" / "README.md").exists()


def test_the_source_name_falls_back_to_the_slug_without_a_client(
    tmp_path: Path, standard_blueprint: Blueprint
) -> None:
    internal = Environment(slug="wolfpack", display_name="Wolfpack", project_id="wolf-proj-1")
    generated = generate_project(internal, tmp_path / "dbt", standard_blueprint)
    assert (generated.root / "models" / "staging" / "wolfpack").is_dir()


# ---- refusing what cannot be generated -----------------------------------------------------


def test_a_blueprint_with_no_dbt_model_layers_is_refused(
    tmp_path: Path, environment: Environment, standard_blueprint: Blueprint
) -> None:
    """A blueprint is free to rename layers — that is the customisation seam — but a project
    generated from one with no recognisable model layer is an empty shell that silently does
    nothing."""
    odd = standard_blueprint.model_copy(
        update={"layers": [standard_blueprint.layers[0]], "serving_layer": ""}
    )
    with pytest.raises(ConfigError, match="declares none of dbt's model layers"):
        generate_project(environment, tmp_path / "dbt", odd)


def test_the_package_does_not_import_dbt_at_module_scope() -> None:
    """Installing dbt is a 10x footprint increase, which is why the extra is optional. A
    top-level import would quietly make it mandatory for everyone."""
    import ast

    import bqlooker.dbt as package

    root = Path(package.__file__).parent
    for module in sorted(root.glob("*.py")):
        tree = ast.parse(module.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("dbt"):
                assert node.col_offset > 0, f"{module.name}: top-level `from dbt...` import"
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("dbt."):
                        assert node.col_offset > 0, f"{module.name}: top-level `import dbt`"
