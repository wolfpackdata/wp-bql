"""The real dbt runner.

``dbt.cli.main`` is imported inside the constructor, never at module scope. Installing
dbt-core and dbt-bigquery takes an environment from 26 packages and 77 MB to 106 and 821 MB,
so the extra is optional — and a top-level import here would quietly make it mandatory for
everyone who installs ``bqlooker``.
"""

from __future__ import annotations

from typing import Any

from ..errors import GoogleCloudUnavailable


class DbtCoreRunner:
    """Invokes dbt-core in-process, rather than shelling out to a binary.

    In-process means there is no ``dbt`` executable to find on ``PATH``, version-pin, or
    redistribute, and the structured result is available directly instead of being parsed
    back out of stdout.
    """

    def __init__(self) -> None:
        try:
            from dbt.cli.main import dbtRunner
        except ImportError as exc:  # pragma: no cover - exercised only without the dbt extra
            raise DbtUnavailable(str(exc)) from exc
        self._runner: Any = dbtRunner()

    def invoke(self, args: list[str]) -> tuple[bool, str]:
        result = self._runner.invoke(args)
        if result.exception is not None:
            return False, str(result.exception)
        return bool(result.success), ""


class DbtUnavailable(GoogleCloudUnavailable):
    """The optional dbt dependencies are not installed.

    Subclasses the Google one only to inherit its exit code (3) and its "an optional extra is
    missing" meaning; the message is entirely different.
    """

    def __init__(self, detail: str = "") -> None:
        message = (
            "dbt is not installed, so there is nothing to run. "
            'Install it with:  pip install -e ".[dbt]"\n'
            "  Be aware this is a large install — dbt-bigquery pulls in Vertex AI, Dataproc "
            "and pandas whether you use them or not."
        )
        if detail:
            message = f"{message}\n  ({detail})"
        # Skip the parent's own message, which is about the Google client libraries.
        Exception.__init__(self, message)
