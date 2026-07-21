from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from bqlooker.looker import DataSourceBinding, build_datasource_url, build_report_url


def test_a_report_url_carries_the_template_id_and_the_report_name() -> None:
    url = build_report_url("template-abc123", "Acme Q3", [])
    params = parse_qs(urlparse(url).query)

    assert params["c.reportId"] == ["template-abc123"]
    assert params["r.reportName"] == ["Acme Q3"]


def test_each_binding_rebinds_one_data_source_to_a_real_table() -> None:
    url = build_report_url(
        "template-abc123",
        "Acme Q3",
        [DataSourceBinding("sales", "acme-analytics-4821", "acme_analysis", "daily_sales")],
    )
    params = parse_qs(urlparse(url).query)

    assert params["ds.sales.connector"] == ["bigQuery"]
    assert params["ds.sales.projectId"] == ["acme-analytics-4821"]
    assert params["ds.sales.datasetId"] == ["acme_analysis"]
    assert params["ds.sales.tableId"] == ["daily_sales"]
    assert params["ds.sales.type"] == ["TABLE"]


def test_multiple_bindings_stay_separate() -> None:
    url = build_report_url(
        "t",
        "r",
        [
            DataSourceBinding("sales", "p", "d", "sales"),
            DataSourceBinding("costs", "p", "d", "costs"),
        ],
    )
    params = parse_qs(urlparse(url).query)

    assert params["ds.sales.tableId"] == ["sales"]
    assert params["ds.costs.tableId"] == ["costs"]


def test_a_datasource_url_points_at_the_bigquery_connector() -> None:
    url = build_datasource_url("acme-analytics-4821", "acme_analysis", "daily_sales")
    params = parse_qs(urlparse(url).query)

    assert urlparse(url).netloc == "lookerstudio.google.com"
    assert params["connectorId"] == ["2"]
    assert params["datasetId"] == ["acme_analysis"]
