"""Running dbt, and reading what it did.

The reporting here is built on dbt's **JSON artifacts**, not on the objects ``dbtRunner``
returns. dbt's own documentation says the objects in ``dbtRunnerResult.result`` "are not
fully contracted and liable to change" and that anything beyond the serialized artifacts
should be treated as internal — so a report built on them would break on a minor dbt upgrade.
``success`` and ``exception`` come from the result object because those are stable; everything
displayed comes from ``target/run_results.json`` and ``target/manifest.json``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

from ..errors import BqlError

# The three modes, and what each actually runs.
#
# `compile` is absent from the offline mode on purpose: the BigQuery adapter opens a
# connection to resolve relations, so `dbt compile` fails without credentials even though
# nothing is written. Verified first-hand — see docs/research/dbt-from-python.md.
#
# `ls` is absent too, though it also runs offline. It writes its node list straight to stdout
# regardless of `--quiet`, which would print the same nodes immediately above the table this
# module renders from the manifest. The manifest already carries everything `ls` would say.
MODE_COMMANDS: dict[str, tuple[list[str], ...]] = {
    "offline": (["parse"],),
    "dry": (["parse"], ["compile"]),
    "real": (["build"],),
}

# dbt's own chatter is suppressed and the report is rendered from artifacts instead. The
# alternative — letting dbt log and filtering the one warning a freshly generated project
# always emits about its empty intermediate/ folder — would mean parsing log lines, and would
# make every first run look like it failed. Errors still print: --quiet suppresses non-error
# output only.
QUIET = ["--quiet"]


@dataclass
class NodeResult:
    """One model or test, and how it went."""

    name: str
    layer: str
    status: str
    resource_type: str
    message: str = ""
    rows_affected: int | None = None

    @property
    def failed(self) -> bool:
        return self.status in {"error", "fail", "runtime error"}


@dataclass
class DbtOutcome:
    """The result of one ``bql dbt build``, in the shape the CLI reports."""

    mode: str
    success: bool
    nodes: list[NodeResult] = field(default_factory=list)
    error: str = ""

    @property
    def failures(self) -> list[NodeResult]:
        return [node for node in self.nodes if node.failed]

    def models_by_layer(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for node in self.nodes:
            if node.resource_type == "model":
                counts[node.layer] = counts.get(node.layer, 0) + 1
        return counts


@runtime_checkable
class DbtRunner(Protocol):
    """Invokes dbt. One method, so a spy is three lines."""

    def invoke(self, args: list[str]) -> tuple[bool, str]:
        """Run dbt with ``args``; return whether it succeeded and any error text."""
        ...


def run(
    runner: DbtRunner,
    project_dir: Path,
    mode: str,
    select: str = "",
    exclude: str = "",
) -> DbtOutcome:
    """Run the commands for ``mode`` in order, stopping at the first failure.

    Stopping early is deliberate: if ``parse`` fails there is nothing for ``compile`` to do,
    and a second wall of errors caused by the first helps nobody.
    """
    if mode not in MODE_COMMANDS:  # pragma: no cover - guarded by the CLI's enum
        raise BqlError(f"Unknown dbt mode {mode!r}.")

    common = ["--project-dir", str(project_dir), "--profiles-dir", str(project_dir)]
    for command in MODE_COMMANDS[mode]:
        args = [*QUIET, *command, *common]
        if command[0] in {"compile", "build"}:
            if select:
                args += ["--select", select]
            if exclude:
                args += ["--exclude", exclude]

        success, error = runner.invoke(args)
        if not success:
            return DbtOutcome(
                mode=mode,
                success=False,
                nodes=read_results(project_dir),
                error=error or f"dbt {command[0]} failed",
            )

    nodes = read_results(project_dir)
    return DbtOutcome(mode=mode, success=not any(n.failed for n in nodes), nodes=nodes)


def read_results(project_dir: Path) -> list[NodeResult]:
    """Read what dbt recorded, from the versioned artifacts rather than the result objects."""
    run_results = project_dir / "target" / "run_results.json"
    manifest_path = project_dir / "target" / "manifest.json"
    if not run_results.exists():
        # `parse` and `ls` write no run_results. Fall back to the manifest, so an offline run
        # can still report the DAG it just validated.
        return _nodes_from_manifest(manifest_path)

    manifest = _load(manifest_path)
    results = _load(run_results)
    nodes: list[NodeResult] = []
    for result in results.get("results", []):
        unique_id = result.get("unique_id", "")
        node = manifest.get("nodes", {}).get(unique_id, {})
        nodes.append(
            NodeResult(
                name=node.get("name") or unique_id.rsplit(".", 1)[-1],
                layer=_layer_of(node),
                status=str(result.get("status", "")),
                resource_type=node.get("resource_type", "model"),
                message=str(result.get("message") or ""),
                rows_affected=(result.get("adapter_response") or {}).get("rows_affected"),
            )
        )
    return sorted(nodes, key=lambda n: (n.layer, n.name))


def _nodes_from_manifest(manifest_path: Path) -> list[NodeResult]:
    manifest = _load(manifest_path)
    nodes = [
        NodeResult(
            name=node.get("name", ""),
            layer=_layer_of(node),
            status="parsed",
            resource_type=node.get("resource_type", "model"),
        )
        for node in manifest.get("nodes", {}).values()
    ]
    return sorted(nodes, key=lambda n: (n.layer, n.name))


def _layer_of(node: dict[str, object]) -> str:
    """Which model folder a node lives in — staging, intermediate or marts."""
    path = str(node.get("path") or "")
    return path.split("/")[0].split("\\")[0] if path else "—"


def _load(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:  # pragma: no cover - a truncated artifact is not worth a crash
        return {}
