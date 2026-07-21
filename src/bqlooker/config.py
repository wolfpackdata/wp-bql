"""Settings and the single overridable data directory.

Every piece of mutable state this application owns — saved environment configs, generated
client documentation, logs — lives under one directory. That directory resolves to a
platform default but is overridable per-process via ``BQL_DATA_DIR``.

That single seam does double duty: it is how the test-instance launcher runs a
factory-fresh copy beside real state, and it is how the automated tests get a scratch
directory without monkey-patching anything.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_data_dir

from .errors import ConfigError

APP_NAME = "bqlooker"
APP_AUTHOR = "Wolfpack"

ENV_DATA_DIR = "BQL_DATA_DIR"
ENV_DEFAULT_PROJECT = "BQL_DEFAULT_PROJECT"
ENV_DEFAULT_LOCATION = "BQL_DEFAULT_LOCATION"
ENV_IMPERSONATE = "BQL_IMPERSONATE_SERVICE_ACCOUNT"

DEFAULT_LOCATION = "US"


def resolve_data_dir(override: str | os.PathLike[str] | None = None) -> Path:
    """Resolve the data directory: explicit argument, then ``BQL_DATA_DIR``, then default.

    The directory is not created here — callers that intend to write use
    :meth:`Settings.ensure_directories`, so a read-only command never leaves a stray
    directory behind on a machine that has never run a real provision.
    """
    if override is not None:
        return Path(override).expanduser().resolve()

    from_env = os.environ.get(ENV_DATA_DIR)
    if from_env:
        stripped = from_env.strip()
        if not stripped:
            raise ConfigError(f"{ENV_DATA_DIR} is set but empty. Unset it or give it a path.")
        return Path(stripped).expanduser().resolve()

    return Path(user_data_dir(APP_NAME, APP_AUTHOR)).resolve()


@dataclass(frozen=True)
class Settings:
    """Resolved, process-wide configuration."""

    data_dir: Path
    default_project: str | None = None
    default_location: str = DEFAULT_LOCATION
    impersonate_service_account: str | None = None

    @classmethod
    def load(cls, data_dir: str | os.PathLike[str] | None = None) -> Settings:
        """Build settings from the environment, with an optional data-dir override."""
        return cls(
            data_dir=resolve_data_dir(data_dir),
            default_project=os.environ.get(ENV_DEFAULT_PROJECT) or None,
            default_location=os.environ.get(ENV_DEFAULT_LOCATION) or DEFAULT_LOCATION,
            impersonate_service_account=os.environ.get(ENV_IMPERSONATE) or None,
        )

    @property
    def environments_dir(self) -> Path:
        """Where saved environment configurations live, one JSON file each."""
        return self.data_dir / "environments"

    @property
    def generated_docs_dir(self) -> Path:
        """Where generated client-facing and internal documentation is written."""
        return self.data_dir / "generated-docs"

    @property
    def logs_dir(self) -> Path:
        """Where apply-run logs are written, one file per run."""
        return self.data_dir / "logs"

    def ensure_directories(self) -> None:
        """Create the data directory tree. Safe to call repeatedly."""
        for directory in (
            self.data_dir,
            self.environments_dir,
            self.generated_docs_dir,
            self.logs_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

    def is_test_instance(self) -> bool:
        """True when running against an explicitly overridden data directory.

        The CLI uses this to badge its output, because a test instance and the real one are
        otherwise indistinguishable on screen — the failure mode the application-spec SOP
        exists to prevent.
        """
        return bool(os.environ.get(ENV_DATA_DIR))
