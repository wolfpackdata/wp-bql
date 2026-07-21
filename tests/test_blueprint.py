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
    assert [layer.key for layer in blueprint.layers] == ["raw", "staging", "clean", "analysis"]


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
    with pytest.raises(BlueprintError, match="analysis"):
        blueprint.layer("nope")
