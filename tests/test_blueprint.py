from __future__ import annotations

from pathlib import Path

import pytest

from bqlooker.blueprint import Blueprint, list_builtin_blueprints, load_blueprint
from bqlooker.errors import BlueprintError

MINIMAL = """
name: minimal
layers:
  - key: raw
    title: Raw
    purpose: Everything, untouched.
"""


def test_the_standard_blueprint_ships_and_loads() -> None:
    assert "standard" in list_builtin_blueprints()
    blueprint = load_blueprint("standard")
    assert [layer.key for layer in blueprint.layers] == [
        "raw",
        "staging",
        "intermediate",
        "marts",
    ]


def test_the_standard_blueprint_avoids_dbts_reserved_analysis_name() -> None:
    # dbt reserves an `analyses/` directory for SQL that is compiled but never materialised.
    # A dataset called `<slug>_analysis` beside a dbt project means two unrelated things.
    blueprint = load_blueprint("standard")
    assert "analysis" not in {layer.key for layer in blueprint.layers}


def test_the_standard_blueprint_names_its_serving_layer() -> None:
    blueprint = load_blueprint("standard")
    assert blueprint.serving_layer == "marts"
    serving = blueprint.serving_layer_or_none()
    assert serving is not None
    assert serving.key == "marts"


def test_layers_carry_a_plain_language_alias_where_the_vocabulary_differs() -> None:
    blueprint = load_blueprint("standard")
    aliases = {layer.key: layer.alias for layer in blueprint.layers}
    assert aliases == {"raw": "", "staging": "", "intermediate": "clean", "marts": "analysis"}


def test_a_serving_layer_naming_no_real_layer_fails_at_load(tmp_path: Path) -> None:
    # Otherwise the typo only surfaces at `bql looker` time, long after the datasets exist.
    source = tmp_path / "bad-serving.yaml"
    source.write_text(MINIMAL + "\nserving_layer: marts\n", encoding="utf-8")
    with pytest.raises(BlueprintError, match="serving_layer"):
        load_blueprint(source)


def test_a_blueprint_may_decline_to_name_a_serving_layer(tmp_path: Path) -> None:
    source = tmp_path / "no-serving.yaml"
    source.write_text(MINIMAL, encoding="utf-8")
    assert load_blueprint(source).serving_layer_or_none() is None


def test_standard_blueprint_ships_with_no_hardcoded_grants() -> None:
    # A blueprint checked into a repo must not carry a real email address; that is one
    # copy-paste away from granting the wrong person access to a client's data.
    blueprint = load_blueprint("standard")
    assert blueprint.grants == []
    assert all(layer.grants == [] for layer in blueprint.layers)


def test_load_blueprint_from_a_path(tmp_path: Path) -> None:
    source = tmp_path / "minimal.yaml"
    source.write_text(MINIMAL, encoding="utf-8")
    blueprint = load_blueprint(source)
    assert blueprint.name == "minimal"


def test_unknown_builtin_name_lists_what_is_available() -> None:
    with pytest.raises(BlueprintError, match="standard"):
        load_blueprint("does-not-exist")


def test_missing_file_is_reported_as_missing(tmp_path: Path) -> None:
    with pytest.raises(BlueprintError, match="does not exist"):
        load_blueprint(tmp_path / "absent.yaml")


def test_malformed_yaml_is_reported_clearly(tmp_path: Path) -> None:
    source = tmp_path / "broken.yaml"
    source.write_text("name: [unclosed\n", encoding="utf-8")
    with pytest.raises(BlueprintError, match="not valid YAML"):
        load_blueprint(source)


def test_a_blueprint_needs_at_least_one_layer(tmp_path: Path) -> None:
    source = tmp_path / "empty.yaml"
    source.write_text("name: empty\nlayers: []\n", encoding="utf-8")
    with pytest.raises(BlueprintError):
        load_blueprint(source)


def test_duplicate_layer_keys_are_rejected(tmp_path: Path) -> None:
    source = tmp_path / "dupe.yaml"
    source.write_text(
        "name: dupe\nlayers:\n"
        "  - {key: raw, title: A, purpose: x}\n"
        "  - {key: raw, title: B, purpose: y}\n",
        encoding="utf-8",
    )
    with pytest.raises(BlueprintError, match="duplicate layer key"):
        load_blueprint(source)


def test_unknown_fields_are_rejected_rather_than_silently_ignored(tmp_path: Path) -> None:
    # A typo'd key that is silently dropped is how a blueprint ends up not doing what it
    # visibly says it does.
    source = tmp_path / "typo.yaml"
    source.write_text(MINIMAL + "\nlabelz: {a: b}\n", encoding="utf-8")
    with pytest.raises(BlueprintError):
        load_blueprint(source)


def test_grants_merge_blueprint_wide_and_layer_specific_without_duplicating() -> None:
    blueprint = Blueprint.model_validate(
        {
            "name": "merged",
            "grants": [{"role": "READER", "kind": "userByEmail", "member": "a@example.com"}],
            "layers": [
                {
                    "key": "raw",
                    "title": "Raw",
                    "purpose": "x",
                    "grants": [
                        {"role": "READER", "kind": "userByEmail", "member": "a@example.com"},
                        {"role": "WRITER", "kind": "userByEmail", "member": "b@example.com"},
                    ],
                }
            ],
        }
    )
    grants = blueprint.grants_for(blueprint.layer("raw"))
    assert len(grants) == 2


def test_layer_lookup_names_the_known_layers_when_it_fails() -> None:
    blueprint = load_blueprint("standard")
    with pytest.raises(BlueprintError, match="marts"):
        blueprint.layer("nope")
