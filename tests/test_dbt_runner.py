"""Running dbt and reporting what it did.

Two things are pinned here that the code alone would not make obvious. The offline mode must
not run `compile` — verified first-hand that the BigQuery adapter connects during compilation
and fails without credentials, so an offline mode including it would only ever error. And the
report must be read from dbt's JSON artifacts rather than from the objects `dbtRunner`
returns, which dbt documents as uncontracted and liable to change between versions.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bqlooker.dbt.runner import (
    MODE_COMMANDS,
    QUIET,
    DbtOutcome,
    NodeResult,
    read_results,
    run,
)


class RecordingRunner:
    """A spy. Records what would be invoked without running dbt.

    A full in-memory dbt is YAGNI here: project generation is pure file output tested with
    golden files, and `parse` is cheap and offline enough to exercise for real out of band.
    """

    def __init__(self, fail_on: str = "") -> None:
        self.invocations: list[list[str]] = []
        self._fail_on = fail_on

    def invoke(self, args: list[str]) -> tuple[bool, str]:
        self.invocations.append(args)
        command = next(a for a in args if not a.startswith("-"))
        if self._fail_on and command == self._fail_on:
            return False, f"{command} blew up"
        return True, ""

    @property
    def commands(self) -> list[str]:
        return [next(a for a in args if not a.startswith("-")) for args in self.invocations]


# ---- the three modes ---------------------------------------------------------------------


def test_offline_never_compiles(tmp_path: Path) -> None:
    """The finding this whole shape rests on: `dbt compile` opens a BigQuery connection to
    resolve relations, so it fails without credentials. An offline mode that ran it would
    only ever error."""
    runner = RecordingRunner()
    run(runner, tmp_path, "offline")
    assert runner.commands == ["parse"]
    assert "compile" not in runner.commands


def test_offline_does_not_run_ls_either(tmp_path: Path) -> None:
    """`ls` runs offline happily, but writes its node list to stdout regardless of --quiet,
    which would print the same nodes immediately above the table rendered from the manifest.
    The manifest already carries everything ls would say."""
    runner = RecordingRunner()
    run(runner, tmp_path, "offline")
    assert "ls" not in runner.commands


def test_the_default_dry_run_parses_and_compiles(tmp_path: Path) -> None:
    runner = RecordingRunner()
    run(runner, tmp_path, "dry")
    assert runner.commands == ["parse", "compile"]


def test_a_real_run_builds(tmp_path: Path) -> None:
    runner = RecordingRunner()
    run(runner, tmp_path, "real")
    assert runner.commands == ["build"]


def test_no_mode_ever_passes_empty() -> None:
    """`--empty` zeroes input rows but still executes model SQL against BigQuery. Offering it
    as a dry run would be offering a real run under a reassuring name."""
    every_arg = [arg for commands in MODE_COMMANDS.values() for cmd in commands for arg in cmd]
    assert "--empty" not in every_arg


def test_dbts_own_logging_is_suppressed(tmp_path: Path) -> None:
    """The report is rendered from artifacts, so dbt's chatter is noise — and a freshly
    generated project always warns about its empty intermediate/ folder, which would make
    every first run look like it failed."""
    runner = RecordingRunner()
    run(runner, tmp_path, "dry")
    assert all(set(QUIET) <= set(args) for args in runner.invocations)


def test_a_failure_stops_the_remaining_commands(tmp_path: Path) -> None:
    """If parse fails there is nothing for compile to do, and a second wall of errors caused
    by the first helps nobody."""
    runner = RecordingRunner(fail_on="parse")
    outcome = run(runner, tmp_path, "dry")

    assert runner.commands == ["parse"]
    assert outcome.success is False
    assert "parse blew up" in outcome.error


def test_selection_flags_pass_through_but_not_to_parse(tmp_path: Path) -> None:
    """`dbt parse` takes no --select; passing one would fail the whole run on a flag the
    operator meant for the build."""
    runner = RecordingRunner()
    run(runner, tmp_path, "dry", select="tag:nightly", exclude="stg_*")

    parse_args, compile_args = runner.invocations
    assert "--select" not in parse_args
    assert "--select" in compile_args
    assert "tag:nightly" in compile_args
    assert "stg_*" in compile_args


# ---- reading what dbt recorded -------------------------------------------------------------


def _write_artifacts(root: Path, results: list[dict], nodes: dict) -> None:
    target = root / "target"
    target.mkdir(parents=True, exist_ok=True)
    (target / "manifest.json").write_text(json.dumps({"nodes": nodes}), encoding="utf-8")
    (target / "run_results.json").write_text(json.dumps({"results": results}), encoding="utf-8")


def test_results_are_read_from_the_versioned_artifacts(tmp_path: Path) -> None:
    _write_artifacts(
        tmp_path,
        results=[
            {"unique_id": "model.acme.orders", "status": "success"},
            {"unique_id": "model.acme.stg_acme__orders", "status": "success"},
        ],
        nodes={
            "model.acme.orders": {
                "name": "orders",
                "path": "marts/orders.sql",
                "resource_type": "model",
            },
            "model.acme.stg_acme__orders": {
                "name": "stg_acme__orders",
                "path": "staging/acme/stg_acme__orders.sql",
                "resource_type": "model",
            },
        },
    )
    nodes = read_results(tmp_path)
    assert [(n.layer, n.name) for n in nodes] == [
        ("marts", "orders"),
        ("staging", "stg_acme__orders"),
    ]


def test_a_parse_only_run_still_reports_the_dag(tmp_path: Path) -> None:
    """`parse` and `ls` write no run_results, so an offline run falls back to the manifest —
    otherwise the mode that needs no credentials would report nothing at all."""
    target = tmp_path / "target"
    target.mkdir(parents=True)
    (target / "manifest.json").write_text(
        json.dumps(
            {
                "nodes": {
                    "model.acme.stg_x": {
                        "name": "stg_x",
                        "path": "staging/acme/stg_x.sql",
                        "resource_type": "model",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    nodes = read_results(tmp_path)
    assert [n.status for n in nodes] == ["parsed"]


def test_missing_artifacts_report_nothing_rather_than_crashing(tmp_path: Path) -> None:
    assert read_results(tmp_path) == []


def test_a_failed_node_makes_the_whole_run_unsuccessful(tmp_path: Path) -> None:
    """dbt exits successfully with failing tests in some configurations. Reporting the run as
    fine because the process returned zero would defeat the point of running tests."""
    _write_artifacts(
        tmp_path,
        results=[
            {"unique_id": "test.acme.not_null", "status": "fail", "message": "3 nulls"},
        ],
        nodes={"test.acme.not_null": {"name": "not_null", "path": "", "resource_type": "test"}},
    )
    outcome = run(RecordingRunner(), tmp_path, "real")
    assert outcome.success is False
    assert outcome.failures[0].message == "3 nulls"


# ---- the summary --------------------------------------------------------------------------


def test_models_are_counted_per_layer_and_tests_are_not() -> None:
    outcome = DbtOutcome(
        mode="real",
        success=True,
        nodes=[
            NodeResult("a", "staging", "success", "model"),
            NodeResult("b", "staging", "success", "model"),
            NodeResult("c", "marts", "success", "model"),
            NodeResult("t", "marts", "pass", "test"),
        ],
    )
    assert outcome.models_by_layer() == {"staging": 2, "marts": 1}


@pytest.mark.parametrize("status", ["error", "fail", "runtime error"])
def test_every_failure_status_counts_as_a_failure(status: str) -> None:
    assert NodeResult("x", "marts", status, "model").failed


def test_a_skipped_node_is_not_a_failure() -> None:
    """A model skipped because an upstream one failed is a consequence, not a second problem —
    reporting it as a failure would bury the one that matters."""
    assert not NodeResult("x", "marts", "skipped", "model").failed
