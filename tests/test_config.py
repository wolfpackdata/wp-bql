from __future__ import annotations

from pathlib import Path

import pytest

from bqlooker.config import ENV_DATA_DIR, Settings, resolve_data_dir
from bqlooker.errors import ConfigError


def test_an_explicit_override_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path / "from-env"))
    assert resolve_data_dir(tmp_path / "explicit") == (tmp_path / "explicit").resolve()


def test_the_environment_variable_is_used_when_there_is_no_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path / "from-env"))
    assert resolve_data_dir() == (tmp_path / "from-env").resolve()


def test_the_platform_default_is_used_when_nothing_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(ENV_DATA_DIR, raising=False)
    assert "bqlooker" in str(resolve_data_dir()).lower()


def test_an_empty_environment_variable_is_an_error_not_a_silent_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_DATA_DIR, "   ")
    with pytest.raises(ConfigError, match=ENV_DATA_DIR):
        resolve_data_dir()


def test_resolving_does_not_create_anything(tmp_path: Path) -> None:
    target = tmp_path / "never-created"
    resolve_data_dir(target)
    assert not target.exists()


def test_ensure_directories_creates_the_whole_tree(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_directories()

    for directory in (settings.environments_dir, settings.generated_docs_dir, settings.logs_dir):
        assert directory.is_dir()


def test_ensure_directories_is_safe_to_call_twice(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_directories()
    settings.ensure_directories()
    assert settings.data_dir.is_dir()


def test_is_test_instance_is_true_only_when_the_override_is_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The production and test instances are otherwise indistinguishable on screen, which is
    # the failure this flag exists to prevent.
    settings = Settings(data_dir=tmp_path)
    monkeypatch.delenv(ENV_DATA_DIR, raising=False)
    assert not settings.is_test_instance()

    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    assert settings.is_test_instance()


def test_settings_load_reads_the_google_defaults(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("BQL_DEFAULT_PROJECT", "some-project-1234")
    monkeypatch.setenv("BQL_DEFAULT_LOCATION", "EU")
    monkeypatch.setenv("BQL_IMPERSONATE_SERVICE_ACCOUNT", "sa@example.iam.gserviceaccount.com")

    settings = Settings.load(tmp_path)

    assert settings.default_project == "some-project-1234"
    assert settings.default_location == "EU"
    assert settings.impersonate_service_account == "sa@example.iam.gserviceaccount.com"
