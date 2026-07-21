"""The interactive wizard.

This is the part Ry described as "the part that is automated and nice": a walkthrough that
takes a project name and sprouts a whole environment. It collects the handful of things the
tool genuinely cannot deduce, shows what it will produce, and hands off to plan/apply.

It deliberately does not perform any Google Cloud calls. Collecting configuration and
mutating a cloud project are separate concerns, and keeping them separate means the wizard
is testable and re-runnable without consequence.
"""

from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.table import Table

from .blueprint import load_blueprint
from .config import Settings
from .environment import Environment
from .naming import slugify, validate_slug

# Multi-region locations first: they are the right default for a prototyping warehouse, and
# the choice is permanent, which is exactly the kind of decision a wizard should not bury.
COMMON_LOCATIONS = ["US", "EU", "us-central1", "us-east4", "europe-west2", "australia-southeast1"]


def run_wizard(
    console: Console, settings: Settings, blueprint_name: str = "standard"
) -> Environment:
    """Collect everything needed for a new environment and return it (unsaved)."""
    blueprint = load_blueprint(blueprint_name)

    console.print(
        Panel(
            f"Creating a new environment from blueprint [cyan]{blueprint.name}[/cyan] "
            f"v{blueprint.version}\n\n{blueprint.description.strip()}",
            title="bql new",
            border_style="cyan",
        )
    )

    display_name = Prompt.ask("[bold]Environment name[/bold] (e.g. 'Acme Q3 Analysis')").strip()
    while not display_name:
        display_name = Prompt.ask("[bold]Environment name[/bold] — this one is required").strip()

    suggested_slug = slugify(display_name)
    slug = Prompt.ask(
        "[bold]Slug[/bold] [dim](prefixes every dataset id)[/dim]", default=suggested_slug
    ).strip()
    slug = validate_slug(slug)

    existing = Environment.list_slugs(settings)
    while slug in existing:
        console.print(f"[yellow]An environment named {slug!r} already exists.[/yellow]")
        slug = validate_slug(Prompt.ask("[bold]Slug[/bold]").strip())

    project_id = Prompt.ask(
        "[bold]Google Cloud project id[/bold] [dim](the id, not the display name)[/dim]",
        default=settings.default_project or ...,
    ).strip()

    location = Prompt.ask(
        "[bold]BigQuery location[/bold] [dim](immutable once datasets exist)[/dim]",
        choices=COMMON_LOCATIONS,
        default=settings.default_location or blueprint.default_location,
    )

    is_client_work = Confirm.ask(
        "Is this for a client? [dim](No = an internal Wolfpack environment)[/dim]", default=False
    )
    client_name = Prompt.ask("[bold]Client name[/bold]").strip() if is_client_work else ""

    consultant_email = Prompt.ask(
        "[bold]Consultant Google account[/bold] [dim](granted on every layer; blank to skip)[/dim]",
        default="",
    ).strip()

    # Client work starts read-only by default. Widening access on someone else's data should
    # be a deliberate answer to a question, not the path of least resistance.
    consultant_role = "READER" if is_client_work else "WRITER"
    if (
        consultant_email
        and is_client_work
        and Confirm.ask(
            "Does the consultant need write access to this client's datasets?", default=False
        )
    ):
        consultant_role = "WRITER"

    environment = Environment(
        slug=slug,
        display_name=display_name,
        project_id=project_id,
        location=location,
        blueprint_name=blueprint.name,
        blueprint_source=blueprint_name,
        client_name=client_name,
        consultant_email=consultant_email,
        consultant_role=consultant_role,
    )

    _show_preview(console, environment)
    return environment


def _show_preview(console: Console, environment: Environment) -> None:
    """Show exactly which datasets this environment will produce, before anything is saved."""
    table = Table(title=f"{environment.display_name} → {environment.project_id}")
    table.add_column("Dataset", style="cyan")
    table.add_column("Layer")
    table.add_column("Expiration")
    table.add_column("Purpose")

    for spec in environment.desired_datasets():
        expiry = (
            f"{spec.default_table_expiration_days}d"
            if spec.default_table_expiration_days
            else "none"
        )
        table.add_row(spec.dataset_id, spec.layer_key, expiry, spec.description.split(".")[0] + ".")

    console.print()
    console.print(table)
