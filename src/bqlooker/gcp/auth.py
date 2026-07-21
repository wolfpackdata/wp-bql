"""Credential resolution.

Order of preference, and why:

1. **Service account impersonation** (``BQL_IMPERSONATE_SERVICE_ACCOUNT``) — a human signs
   in once, then borrows a narrowly-scoped service account. No key file ever touches disk,
   which is what Google now recommends over downloading service account keys.
2. **Application Default Credentials** — ``gcloud auth application-default login`` for local
   work, or the attached service account when running on Google infrastructure.

Downloaded service account key files are deliberately *not* a first-class option here. They
are the single most common way a consultant leaks standing access to a client's data, and
nothing in the stage-one workflow needs them.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..errors import GoogleCloudUnavailable, PreflightError

# Read/write on BigQuery plus the ability to read project metadata. Deliberately not
# cloud-platform, so a stray call cannot touch unrelated Google Cloud services.
DEFAULT_SCOPES = (
    "https://www.googleapis.com/auth/bigquery",
    "https://www.googleapis.com/auth/cloud-platform.read-only",
)


@dataclass(frozen=True)
class ResolvedCredentials:
    """Credentials plus a short description of where they came from, for the audit log."""

    credentials: object
    project_id: str | None
    source: str


def resolve_credentials(
    impersonate_service_account: str | None = None,
    scopes: tuple[str, ...] = DEFAULT_SCOPES,
) -> ResolvedCredentials:
    """Resolve credentials, impersonating a service account when one is configured."""
    try:
        import google.auth
        from google.auth import impersonated_credentials
    except ImportError as exc:  # pragma: no cover - exercised only without the gcp extra
        raise GoogleCloudUnavailable(str(exc)) from exc

    try:
        base_credentials, default_project = google.auth.default(scopes=list(scopes))
    except Exception as exc:
        raise PreflightError(
            "No Google credentials found. Run:  gcloud auth application-default login\n"
            f"  (underlying error: {exc})"
        ) from exc

    if not impersonate_service_account:
        return ResolvedCredentials(
            credentials=base_credentials,
            project_id=default_project,
            source="application default credentials",
        )

    impersonated = impersonated_credentials.Credentials(
        source_credentials=base_credentials,
        target_principal=impersonate_service_account,
        target_scopes=list(scopes),
    )
    return ResolvedCredentials(
        credentials=impersonated,
        project_id=default_project,
        source=f"impersonating {impersonate_service_account}",
    )
