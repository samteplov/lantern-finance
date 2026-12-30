"""Chart.js loads only where a chart is drawn (ROADMAP PERF-7).

base.html no longer loads Chart.js (about 260 KB) on every page. A page that
draws a chart fills its chart_scripts block with partials/chart_scripts.html.
This renders every smoke-test page and checks both directions: a page whose
HTML uses Chart.js loads it, and a page that doesn't, doesn't. An HTMX
partial that draws a chart needs the page it's loaded into to load Chart.js.
"""
import re

import pytest

from tests.test_page_smoke import PAGES, POSTGRES_ONLY, _url, client, smoke_app  # noqa: F401

CHART_JS = "vendor/chart.umd.min.js"
# Code that needs window.Chart: inline chart code, or a script built on it.
USES_CHARTS = re.compile(
    r"new Chart\(|(?<!window\.)Chart\.(defaults|register|getChart)|ChartFormat\.|ForecastChart\."
    r"|js/(sparkline|military-career|investments-account-performance|forecast-chart)\.js"
)


def _host(path):
    """The full page an HTMX partial at `path` is loaded into."""
    first = path.strip("/").split("/", 1)[0].split("?", 1)[0]
    return f"/{first}/" if first == "investments" else f"/{first}"


@pytest.mark.parametrize("route,template", PAGES, ids=[route for route, _ in PAGES])
def test_chart_js_is_loaded_exactly_where_charts_are_drawn(client, route, template):  # noqa: F811
    if client.backend == "sqlite" and route in POSTGRES_ONLY:
        pytest.skip("uses Postgres-only SQL; runs in the Postgres pass")
    response = client.get(_url(template), follow_redirects=False)
    if response.status_code != 200 or "text/html" not in response.headers.get("content-type", ""):
        pytest.skip("not an HTML page")
    body = response.text
    draws = bool(USES_CHARTS.search(body))
    if "<html" in body:
        assert draws == (CHART_JS in body), (
            f"{route}: draws a chart but doesn't load Chart.js" if draws
            else f"{route}: loads Chart.js but draws no chart")
    elif draws:
        host = _host(_url(template))
        if client.backend == "sqlite" and host.rstrip("/") + "/" in {p.rstrip("/") + "/" for p in POSTGRES_ONLY}:
            pytest.skip("its page uses Postgres-only SQL")
        page = client.get(host, follow_redirects=True).text
        assert CHART_JS in page, f"{route} draws a chart, but {host} doesn't load Chart.js"


def test_base_template_no_longer_loads_chart_js():
    base = open("app/templates/base.html").read()
    assert CHART_JS not in base and "{% block chart_scripts %}" in base
