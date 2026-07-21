"""Looker Studio linking.

There is no API for creating a Looker Studio report. The only supported programmatic path
is the **Linking API**: you build a URL that opens a copy of a template report with its data
sources rebound to different BigQuery tables, and a human clicks "Edit and share" once to
save it. Everything in this module builds that URL.

This is a real constraint, not a gap in the implementation — see
``docs/research/python-bigquery-capabilities.md``. The tool's job is therefore to get the
operator to a pre-filled Looker Studio screen in one click, not to pretend it can create
dashboards unattended.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote, urlencode

LINKING_API_BASE = "https://lookerstudio.google.com/reporting/create"
CREATE_DATASOURCE_BASE = "https://lookerstudio.google.com/datasources/create"

BIGQUERY_CONNECTOR_ID = "2"


@dataclass(frozen=True)
class DataSourceBinding:
    """One data source in a template report, rebound to a real BigQuery table."""

    alias: str
    project_id: str
    dataset_id: str
    table_id: str

    def as_params(self) -> dict[str, str]:
        """The ``ds.<alias>.*`` parameters the Linking API expects for a BigQuery source."""
        return {
            f"ds.{self.alias}.connector": "bigQuery",
            f"ds.{self.alias}.projectId": self.project_id,
            f"ds.{self.alias}.type": "TABLE",
            f"ds.{self.alias}.datasetId": self.dataset_id,
            f"ds.{self.alias}.tableId": self.table_id,
        }


def build_report_url(
    template_report_id: str,
    report_name: str,
    bindings: list[DataSourceBinding],
) -> str:
    """Build a Linking API URL that opens a copy of a template report against real tables.

    ``template_report_id`` is the id from an existing Looker Studio report's URL. The report
    must be shared such that the person opening the link can view it; a private template
    produces a permissions error rather than a copy.
    """
    params: dict[str, str] = {
        "c.reportId": template_report_id,
        "r.reportName": report_name,
    }
    for binding in bindings:
        params.update(binding.as_params())
    return f"{LINKING_API_BASE}?{urlencode(params, quote_via=quote)}"


def build_datasource_url(project_id: str, dataset_id: str, table_id: str) -> str:
    """Build a URL that opens Looker Studio's 'create data source' screen, pre-filled.

    Useful when there is no template report yet — it gets the operator to a connected
    BigQuery table in one click instead of six console screens.
    """
    params = {
        "connectorId": BIGQUERY_CONNECTOR_ID,
        "projectId": project_id,
        "datasetId": dataset_id,
        "tableId": table_id,
        "billingProjectId": project_id,
        "type": "TABLE",
    }
    return f"{CREATE_DATASOURCE_BASE}?{urlencode(params, quote_via=quote)}"
