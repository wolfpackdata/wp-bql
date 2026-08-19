"""The ``bql`` command line interface.

Design rule, from CLAUDE.md: anything that mutates real Google Cloud state supports
``--dry-run`` and prints the full plan first. ``apply`` is dry by default and needs an
explicit ``--no-dry-run`` to write anything.
"""

from __future__ import annotations

import contextlib
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from . import __version__
from .blueprint import list_builtin_blueprints, load_blueprint
from .collect import plan_collection
from .config import Settings
from .dbt import generate_project
from .dbt.runner import DbtOutcome
from .dbt.runner import run as dbt_run
from .docgen import write_documents
from .environment import Environment
from .errors import BqlError
from .gcp.gateway import BigQueryGateway, BucketState, DatasetState, StorageGateway
from .gcp.memory import InMemoryBigQueryGateway, InMemoryStorageGateway
from .ingest import SignedUpload, object_path, resolve_expiry
from .loading import (
    MANIFEST_SCHEMA,
    MANIFEST_TABLE,
    LoadRecord,
    ObjectInfo,
    raw_dataset_of,
    source_format_for,
    table_name_for,
    validate_table_name,
)
from .looker import build_datasource_url
from .naming import normalize_label_value
from .plan import ActionKind, Plan, apply_plan, build_plan
from .preflight import Severity, run_preflight
from .wizard import run_wizard


def _force_utf8_output() -> None:
    """Make stdout/stderr able to carry the arrows and dashes this CLI prints.

    A Windows console still defaults to a legacy code page (cp1252) in plenty of setups,
    including redirected output. Printing an arrow there raises UnicodeEncodeError and takes
    the whole command down, which is an absurd way to lose a provisioning run. Reconfiguring
    to UTF-8 with replacement means the worst case is a substituted glyph, not a crash.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        # A detached or already-closed stream cannot be reconfigured; that is not worth
        # failing the command over.
        with contextlib.suppress(ValueError, OSError):
            reconfigure(encoding="utf-8", errors="replace")


_force_utf8_output()

app = typer.Typer(
    name="bql",
    help="Provision standardized, layered BigQuery analytics environments.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()


def _offline_object(bucket: str, object_path: str) -> ObjectInfo:
    """A stand-in for a delivered object, so `--offline` can demonstrate a load.

    Its generation says OFFLINE rather than a plausible 19-digit number, for the same reason
    the offline signed URL says it is not a real signature: a demonstration that could be
    mistaken for the real thing is worse than no demonstration.
    """
    return ObjectInfo(
        uri=f"gs://{bucket}/{object_path}",
        generation="OFFLINE",
        size_bytes=0,
        updated_at=datetime.now(UTC),
    )


OfflineOption = Annotated[
    bool,
    typer.Option(
        "--offline",
        help="Run against an in-memory stand-in instead of real BigQuery. No credentials needed.",
    ),
]
DataDirOption = Annotated[
    Path | None,
    typer.Option("--data-dir", help="Override the data directory for this command only."),
]


def _settings(data_dir: Path | None = None) -> Settings:
    settings = Settings.load(data_dir)
    if settings.is_test_instance() or data_dir is not None:
        console.print(
            f"[yellow]TEST INSTANCE[/yellow] — data directory: [dim]{settings.data_dir}[/dim]"
        )
    return settings


def _gateway(
    project_id: str,
    offline: bool,
    settings: Settings,
    seed_datasets: list[DatasetState] | None = None,
) -> BigQueryGateway:
    """Build the right gateway, keeping the offline path a single obvious branch.

    ``seed_datasets`` pre-populates the offline gateway, on the same terms as ``_storage``'s
    seeds: only commands that act on datasets *assumed* to exist may use it. `plan`, `apply`
    and `doctor` must not — reporting what is missing is their entire job.
    """
    if offline:
        console.print(
            "[yellow]offline mode[/yellow] — nothing will be read from or written to Google Cloud"
        )
        seeded = {state.dataset_id: state for state in seed_datasets or []}
        return InMemoryBigQueryGateway(project_id=project_id, datasets=seeded)

    from .gcp.bigquery import BigQueryGateway as RealGateway

    gateway = RealGateway(project_id, settings.impersonate_service_account)
    console.print(f"[dim]authenticated via {gateway.credential_source}[/dim]")
    return gateway


def _storage(
    project_id: str,
    offline: bool,
    settings: Settings,
    seed: BucketState | None = None,
    seed_object: ObjectInfo | None = None,
) -> StorageGateway:
    """The Cloud Storage counterpart of :func:`_gateway`, for the landing bucket.

    ``seed`` and ``seed_object`` pre-populate the offline gateway. Commands that *read* state
    — plan, apply, doctor — must never use them: their whole job is to report what is
    missing, and an offline run pretending the bucket already exists would report nothing to
    do. Commands that act on a resource assumed to exist need them, or their offline path can
    only ever produce "run apply first" and demonstrate nothing.
    """
    if offline:
        buckets = {seed.name: seed} if seed is not None else None
        objects = {seed_object.uri: seed_object} if seed_object is not None else None
        return InMemoryStorageGateway(project_id=project_id, buckets=buckets, objects=objects)

    from .gcp.storage import StorageGateway as RealStorageGateway

    return RealStorageGateway(project_id, settings.impersonate_service_account)


# ---- commands -------------------------------------------------------------------------


@app.command()
def version() -> None:
    """Print the installed version."""
    console.print(f"bqlooker {__version__}")


@app.command()
def blueprints() -> None:
    """List the built-in environment blueprints."""
    table = Table(title="Built-in blueprints")
    table.add_column("Name", style="cyan")
    table.add_column("Layers")
    table.add_column("Description")

    for name in list_builtin_blueprints():
        blueprint = load_blueprint(name)
        table.add_row(
            name,
            " → ".join(layer.key for layer in blueprint.layers),
            blueprint.description.strip(),
        )
    console.print(table)


@app.command()
def new(
    data_dir: DataDirOption = None,
    blueprint_name: Annotated[
        str, typer.Option("--blueprint", help="Built-in blueprint name or path to a YAML file.")
    ] = "standard",
) -> None:
    """Walk through creating a new environment (the wizard)."""
    settings = _settings(data_dir)
    environment = run_wizard(console, settings, blueprint_name)
    path = environment.save(settings)
    console.print(f"\n[green]Saved[/green] environment [cyan]{environment.slug}[/cyan] → {path}")
    console.print(
        f"\nNext:  [bold]bql plan {environment.slug}[/bold]   "
        f"then  [bold]bql apply {environment.slug} --no-dry-run[/bold]"
    )


@app.command(name="list")
def list_environments(data_dir: DataDirOption = None) -> None:
    """List saved environments."""
    settings = _settings(data_dir)
    environments = Environment.list_all(settings)
    if not environments:
        console.print("No environments saved yet. Run [bold]bql new[/bold] to create one.")
        return

    table = Table(title=f"Environments in {settings.data_dir}")
    table.add_column("Slug", style="cyan")
    table.add_column("Project")
    table.add_column("Location")
    table.add_column("Blueprint")
    table.add_column("Client")
    for environment in environments:
        table.add_row(
            environment.slug,
            environment.project_id,
            environment.location,
            environment.blueprint_name,
            environment.client_name or "—",
        )
    console.print(table)


@app.command()
def doctor(
    slug: str,
    offline: OfflineOption = False,
    data_dir: DataDirOption = None,
) -> None:
    """Run pre-flight checks against an environment without changing anything."""
    settings = _settings(data_dir)
    environment = Environment.load(settings, slug)
    blueprint = environment.load_blueprint()
    gateway = _gateway(environment.project_id, offline, settings)
    storage = _storage(environment.project_id, offline, settings)

    report = run_preflight(gateway, environment, blueprint, storage=storage)

    table = Table(title=f"Pre-flight — {slug} ({environment.project_id})")
    table.add_column("Check")
    table.add_column("Result")
    table.add_column("Detail")
    styles = {Severity.OK: "green", Severity.WARN: "yellow", Severity.FAIL: "red"}
    for check in report.checks:
        style = styles[check.severity]
        table.add_row(check.name, f"[{style}]{check.severity.value}[/{style}]", check.detail)
    console.print(table)

    if not report.ok:
        raise typer.Exit(code=2)


@app.command()
def plan(
    slug: str,
    offline: OfflineOption = False,
    data_dir: DataDirOption = None,
) -> None:
    """Show what applying this environment would change."""
    settings = _settings(data_dir)
    environment = Environment.load(settings, slug)
    blueprint = environment.load_blueprint()
    gateway = _gateway(environment.project_id, offline, settings)
    storage = _storage(environment.project_id, offline, settings)

    result = build_plan(gateway, environment, blueprint, storage=storage)
    _print_plan(result)


@app.command()
def apply(
    slug: str,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run/--no-dry-run",
            help="Dry run by default. Pass --no-dry-run to actually write to Google Cloud.",
        ),
    ] = True,
    skip_preflight: Annotated[
        bool, typer.Option("--skip-preflight", help="Apply even if pre-flight checks fail.")
    ] = False,
    offline: OfflineOption = False,
    data_dir: DataDirOption = None,
) -> None:
    """Bring a project in line with its environment blueprint."""
    settings = _settings(data_dir)
    environment = Environment.load(settings, slug)
    blueprint = environment.load_blueprint()
    gateway = _gateway(environment.project_id, offline, settings)
    storage = _storage(environment.project_id, offline, settings)

    report = run_preflight(gateway, environment, blueprint, storage=storage)
    for check in report.failures:
        console.print(f"[red]pre-flight failed[/red] — {check.name}: {check.detail}")
    for check in report.warnings:
        console.print(f"[yellow]warning[/yellow] — {check.name}: {check.detail}")
    if not report.ok and not skip_preflight:
        console.print("\nFix the failures above, or re-run with --skip-preflight to override.")
        raise typer.Exit(code=2)

    result = build_plan(gateway, environment, blueprint, storage=storage)
    _print_plan(result)

    if result.is_empty:
        return

    if dry_run:
        console.print(
            Panel(
                "This was a [bold]dry run[/bold]. Nothing was changed.\n"
                f"To apply for real:  [bold]bql apply {slug} --no-dry-run[/bold]",
                border_style="yellow",
            )
        )
        return

    console.print(
        f"\n[bold red]Applying to real project {environment.project_id}[/bold red] "
        f"({len(result.changes)} change(s))"
    )
    for line in apply_plan(gateway, result, dry_run=False, storage=storage):
        console.print(f"  [green]✓[/green] {line}")

    written = write_documents(settings, environment, blueprint)
    console.print("\nDocumentation regenerated:")
    for path in written:
        console.print(f"  {path}")


dbt_app = typer.Typer(
    name="dbt",
    help="Generate and run the dbt project that transforms this environment's data.",
    no_args_is_help=True,
)
app.add_typer(dbt_app)


@dbt_app.command(name="init")
def dbt_init(
    slug: str,
    output: Annotated[
        Path | None,
        typer.Option("--output", help="Where to write the project. Defaults to the data dir."),
    ] = None,
    offline: OfflineOption = False,
    data_dir: DataDirOption = None,
) -> None:
    """Generate a dbt project bound to this environment.

    Pure local file generation — it touches no Google Cloud state, so there is no
    `--no-dry-run`. With credentials it introspects the raw dataset and emits a source entry
    and a 1:1 staging stub per table; `--offline` generates the same structure from the
    blueprint alone, with an empty source list.
    """
    settings = _settings(data_dir)
    environment = Environment.load(settings, slug)
    blueprint = environment.load_blueprint()

    raw_dataset = f"{environment.slug}_{blueprint.layers[0].key}"
    gateway = _gateway(environment.project_id, offline, settings)
    tables = gateway.list_tables(raw_dataset)
    if not tables:
        console.print(
            f"[yellow]No tables in {raw_dataset} yet[/yellow] — generating the structure with an "
            "empty source list. Load something with [bold]bql load[/bold], then re-run this to "
            "get its source entry and staging stub."
        )

    # The manifest table is bql's own bookkeeping, not client data, so it gets no staging
    # model. Generating `stg_..._bql_load_manifest` would put our audit trail in the client's
    # analytics DAG.
    tables = [t for t in tables if t != MANIFEST_TABLE]

    destination = Path(output) if output else settings.data_dir / "dbt" / environment.slug
    project = generate_project(
        environment,
        destination,
        blueprint,
        raw_tables=tables,
        impersonate_service_account=settings.impersonate_service_account,
    )

    console.print(f"\n[green]Generated[/green] dbt project → {project.root}")
    for path in project.files:
        console.print(f"  {path.relative_to(project.root)}")
    console.print(
        Panel(
            f"[bold]profiles.yml is keyless[/bold] and lives in the data directory, not the "
            f"repo.\n"
            f"Sources declared: {len(project.sources) or 'none yet'}\n\n"
            f"Next:  [bold]bql dbt build {slug}[/bold]",
            border_style="cyan",
        )
    )


@dbt_app.command(name="build")
def dbt_build(
    slug: str,
    select: Annotated[
        str, typer.Option("--select", help="Pass through to dbt's node selection.")
    ] = "",
    exclude: Annotated[str, typer.Option("--exclude", help="Pass through to dbt.")] = "",
    project_dir: Annotated[
        Path | None,
        typer.Option(
            "--project-dir", help="Where the generated project is. Defaults to the data dir."
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run/--no-dry-run",
            help="Dry run by default: parse and compile, writing nothing.",
        ),
    ] = True,
    offline: OfflineOption = False,
    data_dir: DataDirOption = None,
) -> None:
    """Run the generated dbt project and report what it did.

    Three modes, because `dbt compile` is not an offline operation — the BigQuery adapter
    opens a connection to resolve relations, so it needs credentials even though it writes
    nothing:

    \b
      --offline      parse         no credentials. The DAG and where each model lands.
      (default)      parse + compile   read-only. The above, plus the compiled SQL.
      --no-dry-run   build         models and tests, for real.
    """
    settings = _settings(data_dir)
    environment = Environment.load(settings, slug)

    root = Path(project_dir) if project_dir else settings.data_dir / "dbt" / environment.slug
    if not (root / "dbt_project.yml").exists():
        console.print(
            f"[red]No dbt project at[/red] {root}\n"
            f"Generate one first:  [bold]bql dbt init {slug}[/bold]"
        )
        raise typer.Exit(code=1)

    mode = "offline" if offline else ("dry" if dry_run else "real")

    from .dbt.dbt_core import DbtCoreRunner

    outcome = dbt_run(DbtCoreRunner(), root, mode, select=select, exclude=exclude)
    _print_dbt_outcome(outcome, slug, root)

    if not outcome.success:
        raise typer.Exit(code=2)


def _print_dbt_outcome(outcome: DbtOutcome, slug: str, root: Path) -> None:
    """Report from the JSON artifacts dbt wrote, not from its log output."""
    table = Table(title=f"dbt {outcome.mode} — {slug}")
    table.add_column("Layer")
    table.add_column("Node", style="cyan")
    table.add_column("Type")
    table.add_column("Status")
    styles = {"success": "green", "pass": "green", "parsed": "dim", "skipped": "yellow"}
    for node in outcome.nodes:
        style = "red" if node.failed else styles.get(node.status, "white")
        table.add_row(
            node.layer, node.name, node.resource_type, f"[{style}]{node.status}[/{style}]"
        )

    if outcome.nodes:
        console.print(table)
    else:
        console.print(
            "[yellow]The project has no models yet.[/yellow] `bql dbt init` writes the "
            "structure and staging stubs; the intermediate and marts layers start empty, which "
            "is normal — how full they get is a property of the engagement."
        )

    per_layer = outcome.models_by_layer()
    if per_layer:
        console.print(
            "[bold]models:[/bold] "
            + ", ".join(f"{count} in {layer}" for layer, count in sorted(per_layer.items()))
        )

    for node in outcome.failures:
        console.print(f"[red]{node.name}[/red]: {node.message or node.status}")
    if outcome.error:
        console.print(f"[red]dbt error:[/red] {outcome.error}")

    if outcome.success and outcome.mode == "offline":
        console.print(
            "[dim]Offline: parsed only. Compiled SQL needs credentials — the BigQuery "
            "adapter connects to resolve relations even when compiling.[/dim]"
        )
    elif outcome.success and outcome.mode == "dry":
        console.print(
            Panel(
                "This was a [bold]dry run[/bold]. Nothing was written to BigQuery.\n"
                f"Compiled SQL is in {root / 'target' / 'compiled'}\n"
                f"To build for real:  [bold]bql dbt build {slug} --no-dry-run[/bold]",
                border_style="yellow",
            )
        )


@app.command(name="collect")
def collect(
    slug: str,
    source_name: Annotated[
        str | None,
        typer.Option("--source", help="Collect from one named source instead of all of them."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run/--no-dry-run",
            help="Dry run by default. Pass --no-dry-run to actually copy files.",
        ),
    ] = True,
    data_dir: DataDirOption = None,
) -> None:
    """Collect files from the client's own FTP/SFTP server into the landing bucket.

    Nothing is pushed to us and we host nothing: the client hosts the files and issues
    credentials, which live in Secret Manager in their own project and are read only for the
    duration of a connection. Re-running is safe — a file already collected is skipped.

    There is no `--offline` here on purpose. Every part of this command is a conversation with
    somebody else's server, and a fake one would demonstrate nothing worth seeing.
    """
    settings = _settings(data_dir)
    environment = Environment.load(settings, slug)
    blueprint = environment.load_blueprint()

    spec = environment.desired_bucket(blueprint)
    if spec is None:
        console.print(
            f"[yellow]Blueprint {blueprint.name!r} declares no landing bucket[/yellow], so there "
            "is nowhere to collect into."
        )
        raise typer.Exit(code=1)

    sources = environment.transfer_sources
    if source_name:
        sources = [s for s in sources if s.name == source_name]
        if not sources:
            known = ", ".join(t.name for t in environment.transfer_sources) or "none configured"
            console.print(f"[red]No source named {source_name!r}.[/red] Known: {known}")
            raise typer.Exit(code=1)
    if not sources:
        console.print(
            f"Environment [cyan]{slug}[/cyan] has no transfer sources configured. Add one to "
            f"{environment.path_in(settings)} under [cyan]transfer_sources[/cyan]."
        )
        return

    from .gcp.secrets import SecretManagerGateway
    from .gcp.transfer import open_transfer

    storage = _storage(environment.project_id, offline=False, settings=settings)
    secrets = SecretManagerGateway(settings.impersonate_service_account)
    client_or_slug = environment.client_name or environment.slug

    for source in sources:
        # Before a credential is fetched, not after: a source whose transport we would refuse
        # must never cause the secret to be read at all.
        source.check_usable()
        if not source.is_encrypted:
            console.print(
                f"[yellow]{source.name}: using plain FTP[/yellow] — the credential and the "
                "client's data cross the network unencrypted. This source opted in explicitly."
            )

        prefix = f"{normalize_label_value(client_or_slug) or client_or_slug}/{source.name}/"
        already = storage.list_object_sizes(spec.name, prefix)

        credential = secrets.access(source.credential_secret)
        with open_transfer(source, credential) as remote:
            items = plan_collection(remote.list_files(), source, client_or_slug, already)

            table = Table(title=f"Collect — {slug} / {source.name}")
            table.add_column("Remote file", style="cyan")
            table.add_column("Size")
            table.add_column("Action")
            table.add_column("Why")
            for item in items:
                action = "skip" if item.already_collected else "collect"
                style = "dim" if item.already_collected else "green"
                table.add_row(
                    item.remote.name,
                    f"{item.remote.size_bytes:,}",
                    f"[{style}]{action}[/{style}]",
                    item.reason,
                )
            console.print(table)

            pending = [item for item in items if not item.already_collected]
            if not pending:
                console.print(f"[dim]{source.name}: nothing new on the server.[/dim]")
                continue

            if dry_run:
                console.print(
                    Panel(
                        f"This was a [bold]dry run[/bold]. {len(pending)} file(s) would be "
                        f"collected.\nTo collect for real:  "
                        f"[bold]bql collect {slug} --no-dry-run[/bold]",
                        border_style="yellow",
                    )
                )
                continue

            for item in pending:
                data = remote.read(item.remote.path)
                info = storage.upload_object(spec.name, item.object_path, data)
                console.print(
                    f"  [green]OK[/green] {item.remote.name} -> {info.uri} "
                    f"(generation {info.generation})"
                )


@app.command(name="load")
def load(
    slug: str,
    object_path_arg: Annotated[
        str,
        typer.Argument(
            metavar="OBJECT_PATH",
            help="Path of the delivered object inside the landing bucket.",
        ),
    ],
    table: Annotated[
        str | None,
        typer.Option("--table", help="Raw table to load into. Derived from the filename if unset."),
    ] = None,
    source_format: Annotated[
        str | None,
        typer.Option("--format", help="Override the format inferred from the file extension."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run/--no-dry-run",
            help="Dry run by default. Pass --no-dry-run to actually load into BigQuery.",
        ),
    ] = True,
    offline: OfflineOption = False,
    data_dir: DataDirOption = None,
) -> None:
    """Load one object from the landing bucket into the raw dataset, recording where it came from.

    Raw is append-only: this never truncates a table. Correcting a bad load means loading the
    corrected object, not erasing the evidence of the first attempt.
    """
    settings = _settings(data_dir)
    environment = Environment.load(settings, slug)
    blueprint = environment.load_blueprint()

    spec = environment.desired_bucket(blueprint)
    if spec is None:
        console.print(
            f"[yellow]Blueprint {blueprint.name!r} declares no landing bucket[/yellow], so there "
            "is nothing to load from."
        )
        raise typer.Exit(code=1)

    dataset = raw_dataset_of(
        [d.dataset_id for d in environment.desired_datasets(blueprint)],
        blueprint.layers[0].key,
        environment.slug,
    )
    table_id = validate_table_name(table) if table else table_name_for(object_path_arg)
    fmt = source_format or source_format_for(object_path_arg)

    storage = _storage(
        environment.project_id,
        offline,
        settings,
        seed=BucketState(name=spec.name, location=spec.location),
        # Offline has no object store, so a stand-in stands in — clearly labelled, since a
        # generation of "OFFLINE" in a manifest row is unmistakable, where a plausible
        # 19-digit number would not be.
        seed_object=_offline_object(spec.name, object_path_arg) if offline else None,
    )
    obj = storage.get_object(spec.name, object_path_arg)
    if obj is None:
        console.print(f"[red]No object at[/red] gs://{spec.name}/{object_path_arg}")
        raise typer.Exit(code=1)

    record = LoadRecord(destination_table=table_id, source=obj, source_format=fmt)

    table_view = Table(title=f"Load — {slug}")
    table_view.add_column("Field")
    table_view.add_column("Value", style="cyan")
    table_view.add_row("Source object", obj.uri)
    table_view.add_row("Generation", obj.generation)
    table_view.add_row("Size", f"{obj.size_bytes:,} bytes")
    table_view.add_row("Format", fmt)
    table_view.add_row("Destination", f"{environment.project_id}.{dataset}.{table_id}")
    table_view.add_row("Write disposition", record.write_disposition)
    table_view.add_row("Manifest", f"{dataset}.{MANIFEST_TABLE}")
    console.print(table_view)

    if dry_run:
        console.print(
            Panel(
                "This was a [bold]dry run[/bold]. Nothing was loaded.\n"
                + f"To load for real:  [bold]bql load {slug} {object_path_arg} --no-dry-run[/bold]",
                border_style="yellow",
            )
        )
        return

    gateway = _gateway(
        environment.project_id,
        offline,
        settings,
        seed_datasets=[
            DatasetState(dataset_id=d.dataset_id, location=d.location)
            for d in environment.desired_datasets(blueprint)
        ],
    )
    outcome = gateway.load_table_from_uri(
        dataset, table_id, obj.uri, fmt, record.write_disposition, record.labels()
    )
    record.load_job_id = outcome.job_id
    record.row_count = outcome.row_count

    gateway.append_rows(dataset, MANIFEST_TABLE, MANIFEST_SCHEMA, [record.as_row()])

    console.print(
        f"[green]OK[/green] loaded {outcome.row_count:,} row(s) into {dataset}.{table_id} "
        f"(job {outcome.job_id}) and recorded the source object in {MANIFEST_TABLE}"
    )


@app.command(name="upload-url")
def upload_url(
    slug: str,
    filename: Annotated[str, typer.Argument(help="The file the client will send, by name.")],
    source: Annotated[
        str, typer.Option("--source", help="Which system the data comes from; groups the path.")
    ] = "manual",
    expires_minutes: Annotated[
        int | None,
        typer.Option("--expires-minutes", help="How long the link stays valid. Default 24 hours."),
    ] = None,
    offline: OfflineOption = False,
    data_dir: DataDirOption = None,
) -> None:
    """Issue a signed upload URL for one file into this environment's landing bucket.

    The client needs no Google Cloud account, no login, and no permission at all. The URL
    permits exactly one upload to exactly one path — no read, no listing, nothing else.
    """
    settings = _settings(data_dir)
    environment = Environment.load(settings, slug)
    blueprint = environment.load_blueprint()

    spec = environment.desired_bucket(blueprint)
    if spec is None:
        console.print(
            f"[yellow]Blueprint {blueprint.name!r} declares no landing bucket[/yellow], so there "
            "is nowhere to upload to. Add a `landing_bucket` block to the blueprint."
        )
        raise typer.Exit(code=1)

    storage = _storage(
        environment.project_id,
        offline,
        settings,
        seed=BucketState(name=spec.name, location=spec.location),
    )
    path = object_path(environment, filename, source=source)
    expiry = resolve_expiry(expires_minutes)

    url, signer = storage.sign_upload_url(spec.name, path, expiry)
    upload = SignedUpload(
        url=url,
        bucket=spec.name,
        object_path=path,
        method="PUT",
        expires_at=datetime.now().astimezone() + expiry,
        signed_by=signer,
    )

    console.print(
        Panel(
            f"{upload.url}\n\n"
            f"[dim]Lands at[/dim]  {upload.gcs_uri}\n"
            f"[dim]Valid until[/dim]  {upload.expires_at:%Y-%m-%d %I:%M %p %Z}\n"
            f"[dim]Signed by[/dim]  {upload.signed_by}\n\n"
            "[bold]This link is not clickable.[/bold] Uploading to it takes:\n"
            f"  {upload.curl_command()}",
            title=f"Upload URL — {filename}",
            border_style="cyan",
        )
    )


@app.command()
def docs(slug: str, data_dir: DataDirOption = None) -> None:
    """Regenerate the client authorization guide and the internal runbook."""
    settings = _settings(data_dir)
    environment = Environment.load(settings, slug)
    written = write_documents(settings, environment)
    console.print("Written:")
    for path in written:
        console.print(f"  {path}")


@app.command()
def looker(slug: str, data_dir: DataDirOption = None) -> None:
    """Print Looker Studio links for this environment's serving layer.

    Looker Studio has no report-creation API, so the useful thing a tool can do is hand you
    a pre-filled 'create data source' URL rather than pretend it can build the dashboard.
    """
    settings = _settings(data_dir)
    environment = Environment.load(settings, slug)
    blueprint = environment.load_blueprint()

    serving = blueprint.serving_layer_or_none()
    if serving is None:
        known = ", ".join(layer.key for layer in blueprint.layers)
        console.print(
            f"[yellow]Blueprint {blueprint.name!r} declares no serving layer.[/yellow] "
            f"Set [cyan]serving_layer[/cyan] in the blueprint to one of: {known} — "
            "guessing would risk pointing a dashboard at a schema that is expected to churn."
        )
        return

    dataset = next(
        spec.dataset_id
        for spec in environment.desired_datasets(blueprint)
        if spec.layer_key == serving.key
    )
    console.print(
        Panel(
            f"Connect Looker Studio to [cyan]{environment.project_id}.{dataset}[/cyan]\n\n"
            f"{build_datasource_url(environment.project_id, dataset, 'YOUR_TABLE')}\n\n"
            "[dim]Replace YOUR_TABLE with the table or view you want to chart. Looker Studio "
            "cannot be driven headlessly — you will click through one screen to save it.[/dim]",
            title="Looker Studio",
            border_style="cyan",
        )
    )


def _print_plan(result: Plan) -> None:
    table = Table(title=f"Plan — {result.environment_slug} → {result.project_id}")
    table.add_column("Action")
    table.add_column("Resource", style="cyan")
    table.add_column("Why")

    styles = {
        ActionKind.CREATE_DATASET: "green",
        ActionKind.UPDATE_DATASET: "yellow",
        ActionKind.CREATE_BUCKET: "green",
        ActionKind.UPDATE_BUCKET: "yellow",
        ActionKind.NO_CHANGE: "dim",
    }
    for action in result.actions:
        style = styles[action.kind]
        table.add_row(
            f"[{style}]{action.kind.value}[/{style}]",
            action.target,
            "; ".join(action.reasons) or "—",
        )
    console.print(table)
    console.print(f"[bold]{result.summary()}[/bold]")

    for warning in result.warnings:
        console.print(f"[yellow]warning[/yellow] — {warning}")


def main() -> None:
    """Console-script entry point, with expected errors printed rather than traced."""
    try:
        app()
    except BqlError as exc:
        console.print(f"[red]error:[/red] {exc}")
        raise SystemExit(exc.exit_code) from exc


if __name__ == "__main__":  # pragma: no cover
    main()
