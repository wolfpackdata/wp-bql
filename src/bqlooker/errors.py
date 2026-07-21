"""Exception hierarchy.

Every error the CLI is expected to surface to a human derives from :class:`BqlError`, so
``cli.py`` can catch that one type and print a clean message instead of a traceback.
"""

from __future__ import annotations


class BqlError(Exception):
    """Base class for all expected, human-facing failures."""

    exit_code = 1


class ConfigError(BqlError):
    """The on-disk configuration or a user-supplied value is invalid."""


class BlueprintError(BqlError):
    """A blueprint file is missing, malformed, or internally inconsistent."""


class NamingError(BqlError):
    """A generated identifier would violate BigQuery's naming rules."""


class PreflightError(BqlError):
    """A pre-flight check failed; applying would fail partway through."""

    exit_code = 2


class GoogleCloudUnavailable(BqlError):
    """The optional Google Cloud dependencies are not installed."""

    exit_code = 3

    def __init__(self, detail: str = "") -> None:
        message = (
            "The Google Cloud client libraries are not installed. "
            'Install them with:  pip install -e ".[gcp]"'
        )
        if detail:
            message = f"{message}\n  ({detail})"
        super().__init__(message)
