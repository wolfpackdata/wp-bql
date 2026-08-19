"""Generate the documentation that ships alongside a provisioned environment.

Two audiences, two documents:

* **Client-facing authorization guide** — generic, plain-language, no Wolfpack internals.
  It tells the client what BigQuery is, what they are being asked to authorize, exactly
  which roles the consultant needs and why, and how to revoke access later. This is the
  artifact that turns "grant me access to your cloud account" from an alarming request into
  a reviewable one.
* **Internal runbook** — the Wolfpack-side record of what was provisioned where, what the
  layers are for, and what to do next.

Both render from Jinja2 templates so the wording can be edited without touching code.
"""

from __future__ import annotations

from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from jinja2 import Environment as JinjaEnvironment
from jinja2 import StrictUndefined

from .blueprint import Blueprint
from .config import Settings
from .environment import Environment

TEMPLATE_PACKAGE = "bqlooker.templates.docs"

CLIENT_AUTHORIZATION_TEMPLATE = "client-authorization.md.j2"
INTERNAL_RUNBOOK_TEMPLATE = "internal-runbook.md.j2"

# The roles a consultant needs on a client project, and the honest reason for each. These
# appear verbatim in the client-facing document, because a client who cannot see why a role
# is needed is right to refuse it.
CONSULTANT_ROLES = [
    {
        "role": "roles/bigquery.dataEditor",
        "name": "BigQuery Data Editor",
        "why": "Create and load the datasets and tables that hold your data, and update them "
        "as the analysis develops.",
    },
    {
        "role": "roles/bigquery.jobUser",
        "name": "BigQuery Job User",
        "why": "Run queries and load jobs. Without this, no query can be executed at all — "
        "including read-only ones.",
    },
    {
        "role": "roles/bigquery.metadataViewer",
        "name": "BigQuery Metadata Viewer",
        "why": "List datasets and tables and read their schemas, so the tooling can see what "
        "already exists before it changes anything.",
    },
]


def _jinja() -> JinjaEnvironment:
    """A Jinja environment with undefined variables treated as errors.

    A silently-blank field in a document a client is asked to act on is a bug, not a
    cosmetic issue — so an unfilled placeholder fails the render instead.
    """
    return JinjaEnvironment(undefined=StrictUndefined, keep_trailing_newline=True, autoescape=False)


def _render(template_name: str, context: dict[str, object]) -> str:
    source = (resources.files(TEMPLATE_PACKAGE) / template_name).read_text(encoding="utf-8")
    return _jinja().from_string(source).render(**context)


def _context(environment: Environment, blueprint: Blueprint) -> dict[str, object]:
    datasets = environment.desired_datasets(blueprint)
    serving = blueprint.serving_layer_or_none()
    return {
        # None when a blueprint declares no landing bucket. Both templates guard on it
        # rather than assuming one exists, since the field is optional on the model.
        "bucket": environment.desired_bucket(blueprint),
        "bucket_config": blueprint.landing_bucket,
        "env": environment,
        "blueprint": blueprint,
        "datasets": datasets,
        # Resolved from the blueprint rather than by appending "_raw" / "_analysis" to the
        # slug: a runbook that names datasets a custom blueprint never creates is worse than
        # one that omits the advice.
        "landing_dataset": datasets[0] if datasets else None,
        "serving_dataset": next(
            (spec for spec in datasets if serving and spec.layer_key == serving.key), None
        ),
        "roles": CONSULTANT_ROLES,
        "generated_on": datetime.now(UTC).strftime("%Y-%m-%d"),
        "consultant_email": environment.consultant_email or "<consultant email not set>",
        "client_label": environment.client_name or environment.display_name,
    }


def render_client_authorization(environment: Environment, blueprint: Blueprint) -> str:
    """Render the client-facing BigQuery authorization guide."""
    return _render(CLIENT_AUTHORIZATION_TEMPLATE, _context(environment, blueprint))


def render_internal_runbook(environment: Environment, blueprint: Blueprint) -> str:
    """Render the internal Wolfpack runbook for this environment."""
    return _render(INTERNAL_RUNBOOK_TEMPLATE, _context(environment, blueprint))


def write_documents(
    settings: Settings, environment: Environment, blueprint: Blueprint | None = None
) -> list[Path]:
    """Render both documents into the data directory and return the paths written."""
    blueprint = blueprint or environment.load_blueprint()
    settings.ensure_directories()
    destination = settings.generated_docs_dir / environment.slug
    destination.mkdir(parents=True, exist_ok=True)

    written: list[Path] = []
    for filename, body in (
        ("client-authorization.md", render_client_authorization(environment, blueprint)),
        ("internal-runbook.md", render_internal_runbook(environment, blueprint)),
    ):
        path = destination / filename
        path.write_text(body, encoding="utf-8")
        written.append(path)
    return written
