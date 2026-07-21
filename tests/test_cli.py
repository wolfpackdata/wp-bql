from __future__ import annotations

import io
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bqlooker.cli import _force_utf8_output, app
from bqlooker.config import Settings
from bqlooker.environment import Environment

runner = CliRunner()


@pytest.fixture
def seeded(tmp_path: Path) -> Path:
    """A data directory holding one saved environment."""
    settings = Settings(data_dir=tmp_path / "data")
    Environment(
        slug="acme",
        display_name="Acme Q3 Analysis",
        project_id="acme-analytics-4821",
        client_name="Acme Corp",
        consultant_email="ry@wolfstrategyllc.com",
    ).save(settings)
    return settings.data_dir


def test_blueprints_lists_the_standard_layers() -> None:
    result = runner.invoke(app, ["blueprints"])
    assert result.exit_code == 0
    assert "standard" in result.output


def test_list_is_helpful_when_nothing_is_saved(tmp_path: Path) -> None:
    result = runner.invoke(app, ["list", "--data-dir", str(tmp_path)])
    assert result.exit_code == 0
    assert "bql new" in result.output


def test_list_shows_a_saved_environment(seeded: Path) -> None:
    result = runner.invoke(app, ["list", "--data-dir", str(seeded)])
    assert result.exit_code == 0
    assert "acme" in result.output


def test_an_overridden_data_dir_is_badged_as_a_test_instance(seeded: Path) -> None:
    # The test and production instances are otherwise identical on screen.
    result = runner.invoke(app, ["list", "--data-dir", str(seeded)])
    assert "TEST INSTANCE" in result.output


def test_doctor_passes_offline(seeded: Path) -> None:
    result = runner.invoke(app, ["doctor", "acme", "--offline", "--data-dir", str(seeded)])
    assert result.exit_code == 0
    assert "ok" in result.output


def test_plan_reports_four_creates_offline(seeded: Path) -> None:
    result = runner.invoke(app, ["plan", "acme", "--offline", "--data-dir", str(seeded)])
    assert result.exit_code == 0
    assert "4 to create" in result.output


def test_apply_is_a_dry_run_unless_told_otherwise(seeded: Path) -> None:
    result = runner.invoke(app, ["apply", "acme", "--offline", "--data-dir", str(seeded)])
    assert result.exit_code == 0
    assert "dry run" in result.output.lower()
    # A dry run must not produce documentation either — nothing happened.
    assert not (seeded / "generated-docs" / "acme").exists()


def test_apply_for_real_creates_datasets_and_documents(seeded: Path) -> None:
    result = runner.invoke(
        app, ["apply", "acme", "--offline", "--no-dry-run", "--data-dir", str(seeded)]
    )
    assert result.exit_code == 0
    assert "created dataset" in result.output
    assert (seeded / "generated-docs" / "acme" / "client-authorization.md").exists()


def test_an_unknown_environment_exits_cleanly_without_a_traceback(tmp_path: Path) -> None:
    result = runner.invoke(app, ["plan", "nope", "--offline", "--data-dir", str(tmp_path)])
    assert result.exit_code != 0
    assert "Traceback" not in result.output


def test_looker_prints_a_link_to_the_analysis_layer(seeded: Path) -> None:
    result = runner.invoke(app, ["looker", "acme", "--data-dir", str(seeded)])
    assert result.exit_code == 0
    assert "lookerstudio.google.com" in result.output.replace("\n", "")


def test_forcing_utf8_output_survives_a_stream_that_cannot_reconfigure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A Windows console on a legacy code page raises UnicodeEncodeError on the arrows and
    # dashes this CLI prints, which took down whole commands before this existed.
    monkeypatch.setattr("sys.stdout", io.StringIO())
    monkeypatch.setattr("sys.stderr", io.StringIO())
    _force_utf8_output()  # must not raise on a stream with no reconfigure()
