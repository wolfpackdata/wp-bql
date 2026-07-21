"""Shared fixtures.

Every test runs against an isolated data directory. That works because the application has
exactly one data-directory seam (``BQL_DATA_DIR`` / ``Settings.load(data_dir)``) — the same
seam the test-instance launcher uses.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bqlooker.blueprint import Blueprint, load_blueprint
from bqlooker.config import Settings
from bqlooker.environment import Environment
from bqlooker.gcp.memory import InMemoryBigQueryGateway


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings pointed at a throwaway data directory."""
    return Settings(data_dir=tmp_path / "bql-data")


@pytest.fixture
def standard_blueprint() -> Blueprint:
    return load_blueprint("standard")


@pytest.fixture
def environment() -> Environment:
    return Environment(
        slug="acme",
        display_name="Acme Q3 Analysis",
        project_id="acme-analytics-4821",
        location="US",
        client_name="Acme Corp",
        consultant_email="ry@wolfstrategyllc.com",
    )


@pytest.fixture
def gateway(environment: Environment) -> InMemoryBigQueryGateway:
    return InMemoryBigQueryGateway(project_id=environment.project_id)
