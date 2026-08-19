"""The transformation seam.

Mirrors :mod:`bqlooker.gcp`: everything that needs dbt installed lives behind a protocol, so
the domain logic and its tests install and run with no dbt, no credentials and no network.

**Nothing in this package may import dbt at module scope.** Installing dbt-core and
dbt-bigquery takes the environment from 26 packages and 77 MB to 106 packages and 821 MB,
dragging in Vertex AI, Dataproc, google-genai, pandas, pyarrow and MetricFlow — none of which
this product uses, and none of which `dbt-bigquery` lets you decline. That measurement is why
the ``dbt`` extra is optional, and a stray top-level import would quietly make it mandatory
for everyone.
"""

from __future__ import annotations

from .generator import GeneratedProject, generate_project

__all__ = ["GeneratedProject", "generate_project"]
