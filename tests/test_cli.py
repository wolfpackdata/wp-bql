from __future__ import annotations

import io
import re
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


def test_plan_reports_every_dataset_and_the_bucket_offline(seeded: Path) -> None:
    """Four datasets plus the landing bucket — the bucket is planned like any other resource,
    which is the point: the most security-sensitive thing in the environment is not
    provisioned outside the review everything else gets."""
    result = runner.invoke(app, ["plan", "acme", "--offline", "--data-dir", str(seeded)])
    assert result.exit_code == 0
    assert "5 to create" in result.output
    assert "create-bucket" in result.output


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


def test_looker_prints_a_link_to_the_serving_layer(seeded: Path) -> None:
    result = runner.invoke(app, ["looker", "acme", "--data-dir", str(seeded)])
    assert result.exit_code == 0
    output = result.output.replace("\n", "")
    assert "lookerstudio.google.com" in output
    assert "acme_marts" in output


def test_looker_follows_a_custom_blueprints_renamed_serving_layer(
    seeded: Path, tmp_path: Path
) -> None:
    # Renaming layers is the documented customisation seam. `bql looker` used to resolve its
    # target with a hardcoded "analysis" layer key, so any renamed blueprint silently lost it.
    custom = tmp_path / "custom.yaml"
    custom.write_text(
        "name: custom\n"
        "serving_layer: reporting\n"
        "layers:\n"
        "  - {key: landing, title: Landing, purpose: As supplied.}\n"
        "  - {key: reporting, title: Reporting, purpose: What dashboards read.}\n",
        encoding="utf-8",
    )
    Environment(
        slug="custom",
        display_name="Custom",
        project_id="custom-analytics-1",
        blueprint_name="custom",
        blueprint_source=str(custom),
    ).save(Settings(data_dir=seeded))

    result = runner.invoke(app, ["looker", "custom", "--data-dir", str(seeded)])
    assert result.exit_code == 0
    assert "custom_reporting" in result.output.replace("\n", "")


def test_looker_refuses_to_guess_when_no_serving_layer_is_declared(
    seeded: Path, tmp_path: Path
) -> None:
    # Guessing risks pointing a dashboard at a schema expected to churn; the breakage would
    # surface as a broken chart in front of a client.
    custom = tmp_path / "unserved.yaml"
    custom.write_text(
        "name: unserved\nlayers:\n  - {key: landing, title: Landing, purpose: As supplied.}\n",
        encoding="utf-8",
    )
    Environment(
        slug="unserved",
        display_name="Unserved",
        project_id="unserved-analytics-1",
        blueprint_name="unserved",
        blueprint_source=str(custom),
    ).save(Settings(data_dir=seeded))

    result = runner.invoke(app, ["looker", "unserved", "--data-dir", str(seeded)])
    assert result.exit_code == 0
    assert "serving_layer" in result.output.replace("\n", "")
    assert "lookerstudio.google.com" not in result.output.replace("\n", "")


def test_forcing_utf8_output_survives_a_stream_that_cannot_reconfigure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A Windows console on a legacy code page raises UnicodeEncodeError on the arrows and
    # dashes this CLI prints, which took down whole commands before this existed.
    monkeypatch.setattr("sys.stdout", io.StringIO())
    monkeypatch.setattr("sys.stderr", io.StringIO())
    _force_utf8_output()  # must not raise on a stream with no reconfigure()


def test_upload_url_prints_a_link_and_the_command_that_uses_it(seeded: Path) -> None:
    result = runner.invoke(
        app,
        [
            "upload-url",
            "acme",
            "q3-orders.csv",
            "--source",
            "shopify",
            "--offline",
            "--data-dir",
            str(seeded),
        ],
    )
    assert result.exit_code == 0
    assert "q3-orders.csv" in result.output
    assert "curl -X PUT" in result.output
    # The offline signature must be recognisably fake, so a demonstration URL is never
    # mistaken for a live one. Rich wraps the URL inside a panel, so compare against the
    # output with the box drawing and wrapping removed rather than against raw lines.
    assert "OFFLINE-NOT-A-REAL-SIGNATURE" in _unwrapped(result.output)


def test_upload_url_rejects_an_expiry_beyond_googles_cap(seeded: Path) -> None:
    result = runner.invoke(
        app,
        [
            "upload-url",
            "acme",
            "a.csv",
            "--expires-minutes",
            "20000",
            "--offline",
            "--data-dir",
            str(seeded),
        ],
    )
    assert result.exit_code != 0


def test_load_is_a_dry_run_unless_told_otherwise(seeded: Path) -> None:
    result = runner.invoke(
        app,
        [
            "load",
            "acme",
            "acme-corp/shopify/2026/08/19/q3-orders.csv",
            "--offline",
            "--data-dir",
            str(seeded),
        ],
    )
    assert result.exit_code == 0
    flat = _unwrapped(result.output)
    assert "acme_raw.q3_orders" in flat
    assert "WRITE_APPEND" in flat
    assert "Thiswasadryrun.Nothingwasloaded." in flat


def test_load_records_the_source_object_in_the_manifest(seeded: Path) -> None:
    result = runner.invoke(
        app,
        [
            "load",
            "acme",
            "acme-corp/shopify/2026/08/19/q3-orders.csv",
            "--offline",
            "--no-dry-run",
            "--data-dir",
            str(seeded),
        ],
    )
    assert result.exit_code == 0
    assert "bql_load_manifest" in _unwrapped(result.output)


def test_load_refuses_a_file_whose_format_it_cannot_tell(seeded: Path) -> None:
    """Guessing would produce a load that succeeds and writes nonsense into raw."""
    result = runner.invoke(
        app,
        [
            "load",
            "acme",
            "acme-corp/x/2026/08/19/export.dat",
            "--offline",
            "--data-dir",
            str(seeded),
        ],
    )
    assert result.exit_code != 0


def test_dbt_init_generates_a_project_offline(seeded: Path, tmp_path: Path) -> None:
    out = tmp_path / "generated"
    result = runner.invoke(
        app,
        ["dbt", "init", "acme", "--offline", "--output", str(out), "--data-dir", str(seeded)],
    )
    assert result.exit_code == 0
    assert (out / "dbt_project.yml").exists()
    assert (out / "profiles.yml").exists()
    assert (out / "models" / "marts" / "README.md").exists()


def test_dbt_init_does_not_generate_a_staging_model_for_our_own_manifest(
    seeded: Path, tmp_path: Path
) -> None:
    """The load manifest is bql's bookkeeping, not client data. A staging model for it would
    put our audit trail in the client's analytics DAG."""
    out = tmp_path / "generated"
    runner.invoke(
        app,
        ["dbt", "init", "acme", "--offline", "--output", str(out), "--data-dir", str(seeded)],
    )
    staging = out / "models" / "staging"
    assert not list(staging.rglob("*bql_load_manifest*"))


def test_dbt_build_without_a_generated_project_says_to_init_first(seeded: Path) -> None:
    result = runner.invoke(app, ["dbt", "build", "acme", "--offline", "--data-dir", str(seeded)])
    assert result.exit_code == 1
    assert "bql dbt init acme" in _unwrapped(result.output).replace(
        "bqldbtinitacme", "bql dbt init acme"
    )


def test_dbt_build_without_the_dbt_extra_fails_with_an_instruction(
    seeded: Path, tmp_path: Path
) -> None:
    """The `dbt` extra is optional because installing it is a measured 10x footprint increase.
    Its absence has to read as an instruction rather than an ImportError traceback — and carry
    exit code 3, the same as the `gcp` extra, so a script can tell "not installed" apart from
    "the build failed".

    dbt is deliberately absent from the dev extra, so this is the path CI exercises.
    """
    from bqlooker.dbt.dbt_core import DbtUnavailable

    out = tmp_path / "generated"
    runner.invoke(
        app, ["dbt", "init", "acme", "--offline", "--output", str(out), "--data-dir", str(seeded)]
    )
    result = runner.invoke(
        app,
        ["dbt", "build", "acme", "--offline", "--project-dir", str(out), "--data-dir", str(seeded)],
    )

    assert isinstance(result.exception, DbtUnavailable)
    assert result.exception.exit_code == 3
    message = str(result.exception)
    assert 'pip install -e ".[dbt]"' in message
    assert "large install" in message


def _unwrapped(output: str) -> str:
    """Panel output with box drawing and line wrapping stripped out.

    Rich breaks a long URL across several bordered lines, so asserting on a substring of
    one line means asserting on whatever terminal width the test happened to run at.
    """
    return re.sub(r"[\s│─┌┐└┘]+", "", output)
