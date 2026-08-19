"""Reading credentials from Google Secret Manager, in the client's own project.

A credential for a client's FTP server is the client's secret, so it lives in the client's
project — not in ours, not in an environment JSON, not in Notion. `bql` resolves it at the
moment it is needed and holds it no longer than the connection lasts.

There is deliberately no write path here. Creating the secret is the client's admin's job,
in the bootstrap script; a tool that could write secrets would need a permission we should
not be asking for.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..errors import GoogleCloudUnavailable, PreflightError

# The one permission this needs. Named here so pre-flight and the bootstrap script can agree.
REQUIRED_SECRET_PERMISSIONS = ["secretmanager.versions.access"]


@runtime_checkable
class SecretGateway(Protocol):
    """Resolves a Secret Manager version to its value."""

    def access(self, version_name: str) -> str:
        """Return the secret's value, or raise if it cannot be read."""
        ...


class InMemorySecretGateway:
    """A stand-in for tests and ``--offline``.

    Returns a value only for secrets a test explicitly seeded. It does **not** invent one for
    an unknown name: a test that passes because the fake handed out a plausible password
    would be testing nothing.
    """

    def __init__(self, secrets: dict[str, str] | None = None) -> None:
        self._secrets = dict(secrets or {})
        self.accessed: list[str] = []

    def access(self, version_name: str) -> str:
        self.accessed.append(version_name)
        if version_name not in self._secrets:
            raise PreflightError(
                f"No secret seeded at {version_name} in this offline run. Drop --offline to "
                "read the real one from Secret Manager."
            )
        return self._secrets[version_name]


class SecretManagerGateway:
    """Reads from real Secret Manager."""

    def __init__(self, impersonate_service_account: str | None = None) -> None:
        try:
            from google.cloud import secretmanager
        except ImportError as exc:  # pragma: no cover - exercised only without the gcp extra
            raise GoogleCloudUnavailable(str(exc)) from exc

        from .auth import DEFAULT_SCOPES, resolve_credentials

        resolved = resolve_credentials(impersonate_service_account, DEFAULT_SCOPES)
        self._client = secretmanager.SecretManagerServiceClient(credentials=resolved.credentials)

    def access(self, version_name: str) -> str:
        from google.api_core import exceptions as api_exceptions

        try:
            response = self._client.access_secret_version(name=version_name)
        except api_exceptions.NotFound as exc:
            raise PreflightError(
                f"No secret version at {version_name}. The client's admin creates this in "
                "their own project as part of onboarding — it is not something `bql` can "
                "create, deliberately."
            ) from exc
        except api_exceptions.PermissionDenied as exc:
            raise PreflightError(
                f"Not permitted to read {version_name}. The engagement identity needs "
                "roles/secretmanager.secretAccessor on that secret — scoped to the one "
                "secret, not to the project."
            ) from exc

        return response.payload.data.decode("utf-8")
