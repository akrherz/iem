"""Run a bunch of URLs through the autoplot system."""

from contextlib import nullcontext
from pathlib import Path

import pytest
import requests
from bs4 import BeautifulSoup
from iemweb.autoplot.index import (
    DAT_GID_RE,
    add_boilerplate_to_res,
    add_content_to_res,
    add_to_plotvars,
    application,
    compute_dat_label,
    dat_handler,
    generate,
    generate_form,
    get_cookie_value,
    get_timing,
    networkselect_handler,
    numeric_handler,
    set_cookie,
)
from markupsafe import Markup
from pyiem.exceptions import BadWebRequest
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request


def _request(query: str = "") -> Request:
    """Build a werkzeug Request."""
    return Request(EnvironBuilder(query_string=query).get_environ())


def get_test_urls() -> list[str]:
    """yield a list of URLs to test."""
    listfn = Path(__file__).parent / "urllist_index.txt"
    res = []
    with open(listfn) as fh:
        for line_in in fh:
            line = line_in.strip()
            if line == "" or line.startswith("#"):
                continue
            res.append(line)
    return res


@pytest.mark.parametrize("url", get_test_urls())
def test_urls(wsgi_client, url):
    """Run the test."""
    c = wsgi_client(application)
    res = c.get(url)
    assert res.status_code == 200


def test_cookie_set_to_all(wsgi_client):
    """Test handling of when cookie is set to _ALL."""
    cl = wsgi_client(application)
    cl.set_cookie("station_WFO", "_ALL")
    res = cl.get("?q=72")
    assert res.status_code == 200


def test_bad_network():
    """Test the provision of a bad network."""
    with pytest.raises(BadWebRequest):
        networkselect_handler("XXXX<script>", {"network": ""}, {"pltvars": []})


def test_invalid_sector_rejected_by_form(monkeypatch):
    """The form uses the same sector validation as the plot endpoint."""
    from iemweb.autoplot import index
    from iemweb.autoplot.description import describe
    from iemweb.autoplot.meta import import_script

    mod = import_script(84)
    monkeypatch.setattr(
        index, "get_scriptmod_and_meta", lambda _: (mod, describe(mod))
    )
    with pytest.raises(BadWebRequest, match="Invalid sector for sector"):
        generate_form(84, _request("sector=XX"), [])


def test_cookie_values_are_encoded():
    """Cookie values cannot alter the Set-Cookie header."""
    headers = []
    set_cookie({}, headers, "state", "IA; Path=/")
    assert headers == [
        (
            "Set-Cookie",
            "state=IA%3B%20Path%3D%2F; Path=/plotting/auto/; Max-Age=8640000",
        )
    ]
    assert (
        get_cookie_value(
            {"type": "state", "name": "state"}, {"state": "IA%3B%20Path%3D%2F"}
        )
        == "IA; Path=/"
    )

    set_cookie({"state": "IA%3B%20Path%3D%2F"}, headers, "state", "IA; Path=/")
    assert len(headers) == 1


def test_plotvars_use_unescaped_scalar_values():
    """HTML escaping for the form does not alter plot variable values."""
    res = {"pltvars": []}
    add_to_plotvars(
        "A&amp;B &quot;quote&quot; &#x27;",
        _request(),
        {"type": "text", "name": "label"},
        res,
    )
    assert res["pltvars"] == ['label:A&B "quote" \'']


def test_multiple_plotvars_preserve_entity_text():
    """Multiple values bypass scalar form escaping."""
    res = {"pltvars": []}
    add_to_plotvars(
        ["A&amp;B"], _request(), {"type": "text", "name": "label"}, res
    )
    assert res["pltvars"] == ["label:A&amp;B"]


def test_plot_image_url_is_html_escaped():
    """Dynamic chart URLs are safe in HTML attributes."""
    res = {
        "imguri": '/plotting/auto/plot/1/label:A&B"quote',
        "image": "",
        "extrascripts": "",
        "headextra": "",
    }
    add_content_to_res("js", 1, res)
    soup = BeautifulSoup(res["extrascripts"], "html.parser")
    script = soup.select_one('script[src$=".js"]:last-child')
    assert script is not None
    assert script["src"] == '/plotting/auto/plot/1/label:A&B"quote.js'
    assert "&amp;" in res["extrascripts"]
    assert "&#34;" in res["extrascripts"]


def test_template_escapes_plain_strings():
    """Untrusted strings are escaped unless explicitly marked as HTML."""
    from iemweb.autoplot import index

    html = index._templates["form"](1, "<script>alert(1)</script>", "")
    soup = BeautifulSoup(html, "html.parser")
    assert soup.select_one("#myForm script") is None
    assert "<script>alert(1)</script>" in soup.get_text()


def test_maptable_url_does_not_create_attributes():
    """Plot URL data remains within the GeoJSON source attribute."""
    url = '/plot/a" onmouseover="alert(1)&b'
    res = {"imguri": url, "image": "", "headextra": "", "extrascripts": ""}
    add_content_to_res("maptable", 1, res)
    soup = BeautifulSoup(res["image"], "html.parser")
    maptable = soup.select_one(".iem-maptable")
    assert maptable is not None
    assert maptable["data-geojson-src"] == f"{url}.geojson"
    assert not maptable.has_attr("onmouseover")


def test_text_report_renders_as_text(monkeypatch):
    """Report text cannot introduce HTML markup into the response."""

    class Response:
        text = '<script>alert("x")</script> & data'

        def raise_for_status(self):
            pass

    monkeypatch.setattr(
        "iemweb.autoplot.index.requests.get",
        lambda *_args, **_kwargs: Response(),
    )
    res = {"imguri": "/plot/1/", "image": ""}
    add_content_to_res("text", 1, res)
    soup = BeautifulSoup(res["image"], "html.parser")
    assert soup.select_one("script") is None
    report = soup.select_one("pre")
    assert report is not None
    assert report.get_text() == f"\n{Response.text}"


def test_feature_titles_are_escaped(monkeypatch):
    """Feature titles remain text inside the rendered HTML fragment."""
    from iemweb.autoplot import index

    frame = index.pd.DataFrame(
        {"title": ["<script>alert(1)</script> & text"]},
        index=index.pd.to_datetime(["2024-01-01"]),
    )
    monkeypatch.setattr(
        index, "get_sqlalchemy_conn", lambda *_args: nullcontext(None)
    )
    monkeypatch.setattr(index.pd, "read_sql", lambda *_args, **_kwargs: frame)
    html = index.features_for_id({"frontend": None}, 1)
    soup = BeautifulSoup(html, "html.parser")
    assert soup.select_one("script") is None
    assert "<script>alert(1)</script> & text" in soup.get_text()


@pytest.mark.parametrize("fmt", ["png", "svg", "pdf"])
def test_chart_template_escapes_url(monkeypatch, fmt):
    """Image and PDF templates retain escaped URLs and chart controls."""
    monkeypatch.setattr("iemweb.autoplot.index.get_timing", lambda _: 4)
    res = {"imguri": '/plot/a&b"c', "image": ""}
    add_content_to_res(fmt, 1, res)
    soup = BeautifulSoup(res["image"], "html.parser")
    if fmt == "pdf":
        obj = soup.select_one("object")
        embed = soup.select_one("embed")
        assert obj is not None
        assert obj["src"] == '/plot/a&b"c.pdf'
        assert embed is not None
        assert embed["src"] == '/plot/a&b"c.pdf'
    else:
        image = soup.select_one("#theimage")
        progress = soup.select_one("#willload")
        assert image is not None
        assert image["src"] == f'/plot/a&b"c.{fmt}'
        assert progress is not None
        assert progress["data-timingsecs"] == "5"
    assert "&amp;" in res["image"]
    assert "&#34;" in res["image"]


@pytest.mark.parametrize(
    ("flags", "extensions"),
    [
        ({}, set()),
        ({"report": True}, {"txt"}),
        ({"data": True}, {"csv", "xlsx"}),
        ({"maptable": True, "raster": True}, {"geojson", "geotiff"}),
        (
            {"report": True, "data": True, "maptable": True, "raster": True},
            {"txt", "csv", "xlsx", "geojson", "geotiff"},
        ),
    ],
)
def test_download_template_options(flags, extensions):
    """Only supported downloads are rendered with escaped URLs."""
    meta = {"maptable": False, **flags}
    res = {"imguri": '/plot/a&b"c', "nassmsg": "", "dataextra": ""}
    add_boilerplate_to_res("png", meta, res, 42, "<input name='test'>")
    soup = BeautifulSoup(res["dataextra"], "html.parser")
    assert {link["href"] for link in soup.select("a")} == {
        f'/plot/a&b"c.{ext}' for ext in extensions
    }
    if extensions:
        assert "&amp;" in res["dataextra"]
        assert "&#34;" in res["dataextra"]
        if not flags.get("report"):
            assert "</div>" not in res["dataextra"]
    else:
        assert res["dataextra"] == ""
    form = BeautifulSoup(res["formhtml"], "html.parser")
    apid = form.select_one("input[name=q]")
    assert apid is not None
    assert apid["value"] == "42"
    assert form.select_one("input[name=test]") is not None


def test_page_template_includes_existing_fragments(monkeypatch):
    """Page composition keeps form, image, feature, and asset fragments."""
    res = {
        "title": "Chart <example>",
        "formhtml": Markup('<form id="example"></form>'),
        "description": Markup("<p>Description</p>"),
        "image": Markup('<img id="theimage">'),
        "dataextra": Markup("<p>Downloads</p>"),
        "issues": Markup("<p>Issues</p>"),
        "extrascripts": Markup('<script src="/extra.js"></script>'),
        "headextra": Markup('<link href="/extra.css">'),
    }
    monkeypatch.setattr(
        "iemweb.autoplot.index.generate_form", lambda *_args: res
    )
    monkeypatch.setattr(
        "iemweb.autoplot.index.features_for_id",
        lambda *_args: Markup("<p>Features</p>"),
    )
    monkeypatch.setattr(
        "iemweb.autoplot.index.generate_overview",
        lambda _: Markup("<p>Overview</p>"),
    )
    page = generate(1, _request(), [])
    soup = BeautifulSoup(page["content"], "html.parser")
    assert soup.select_one("#chart-select") is not None
    assert soup.select_one("#example") is not None
    assert soup.select_one("#theimage") is not None
    title = soup.select_one("h1")
    assert title is not None
    assert "Chart <example>" in title.get_text()
    assert title.select_one("example") is None
    assert "This application dynamically generates" not in soup.get_text()
    assert len(soup.select('a[href="/explorer/"]')) == 1
    chart_selector = soup.select_one("details.chart-selector")
    assert chart_selector is not None
    assert not chart_selector.has_attr("open")
    assert chart_selector.select_one("#chart-select") is not None
    description = soup.select_one("details.plot-description")
    assert description is not None
    assert not description.has_attr("open")
    paragraph = description.select_one("p")
    assert paragraph is not None
    assert paragraph.get_text() == "Description"
    columns = soup.select(".autoplot-options, .autoplot-output")
    assert len(columns) == 2
    assert "col-xl-4" in columns[0]["class"]
    assert columns[0].select_one("#example") is not None
    assert "col-xl-8" in columns[1]["class"]
    assert columns[1].select_one("#theimage") is not None
    assert all(text in soup.get_text() for text in ("Features", "Overview"))
    assert 'src="/extra.js"' in page["jsextra"]
    assert 'href="/extra.css"' in page["headextra"]


def test_overview_has_no_empty_options_column(monkeypatch):
    """Without a selected plot the overview keeps the full page width."""
    monkeypatch.setattr(
        "iemweb.autoplot.index.generate_overview",
        lambda _: Markup('<div id="overview">Overview</div>'),
    )
    page = generate(0, _request(), [])
    soup = BeautifulSoup(page["content"], "html.parser")
    assert soup.select_one(".autoplot-options") is None
    output = soup.select_one(".autoplot-output")
    assert output is not None
    assert "col-xl-8" not in output["class"]
    assert soup.select_one("#overview") is not None
    assert soup.select_one("details.chart-selector") is None
    assert soup.select_one("#chart-select") is not None
    assert "This application dynamically generates" in soup.get_text()


def test_long_description_is_preserved_in_disclosure(wsgi_client):
    """Long plot guidance remains available without occupying the page."""
    res = wsgi_client(application).get("?q=90&_wait=yes")
    soup = BeautifulSoup(res.data, "html.parser")
    description = soup.select_one("details.plot-description")
    assert description is not None
    assert not description.has_attr("open")
    assert description.select_one("table") is not None
    assert "This app can be very slow" in description.get_text()


def test_waiting_page_keeps_options_column(wsgi_client):
    """Network changes retain the options layout without generating a plot."""
    res = wsgi_client(application).get("?q=175&_wait=yes")
    soup = BeautifulSoup(res.data, "html.parser")
    assert soup.select_one(".autoplot-options.col-xl-4 #myForm") is not None
    assert soup.select_one(".autoplot-output.col-xl-8") is not None
    assert soup.select_one("#theimage") is None


def test_plot_page_preserves_escaped_parameter_in_form_and_image(wsgi_client):
    """Escaped form values and plot URLs survive both rendering layers."""
    res = wsgi_client(application).get("?q=98&thres=A%26B%22quote")
    soup = BeautifulSoup(res.data, "html.parser")
    field = soup.select_one('input[name="thres"]')
    image = soup.select_one("#theimage")
    assert field is not None
    assert field["value"] == 'A&B"quote'
    assert image is not None
    assert 'thres:A&B"quote' in image["src"]


@pytest.mark.parametrize("query", ["", "?q=175&_wait=yes"])
def test_chart_page_stays_inside_main_container(wsgi_client, query):
    """The selector and plot content remain inside the page container."""
    res = wsgi_client(application).get(query)
    soup = BeautifulSoup(res.data, "html.parser")
    container = soup.select_one("main > .container-fluid")
    assert container is not None
    assert container.select_one('form[name="t"] #chart-select') is not None
    assert container.select_one(".autoplot-output") is not None
    if query:
        assert (
            container.select_one(".chart-selector #chart-select") is not None
        )
        assert container.select_one(".autoplot-options #myForm") is not None
        assert (
            container.select_one(
                '.autoplot-output a[href="/info/contacts.php"]'
            )
            is not None
        )
        assert any(
            "IEM Daily Features using this plot" in heading.get_text()
            for heading in container.select("h3")
        )
        selector_html = (
            res.get_data(as_text=True)
            .split(
                '<details class="card mb-3 autoplot-disclosure '
                'chart-selector">',
                1,
            )[1]
            .split("</details>", 1)[0]
        )
        assert "</form>" in selector_html


@pytest.mark.parametrize(
    ("global_id", "is_valid"),
    [
        ("{495DE596-B299-41FE-9C90-13C87E43FE0B}", True),
        ("{------------------------------------}", False),
        ("{495DE596B299-41FE-9C90-13C87E43FE0B}", False),
    ],
)
def test_dat_global_id_format(global_id, is_valid):
    """DAT IDs must use the canonical braced GUID format."""
    assert bool(DAT_GID_RE.fullmatch(global_id)) is is_valid


def test_dat_options_escape_api_fields(monkeypatch):
    """External DAT fields are escaped before HTML output."""
    attributes = {
        "globalid": '" onfocus="alert(1)',
        "wfo": "DMX",
        "efscale": "EF1",
        "event_id": "<script>alert(1)</script>",
        "starttime": 1761500000000,
        "length": 1.2,
    }

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"features": [{"attributes": attributes}]}

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def get(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr("iemweb.autoplot.index.requests.Session", Session)
    form = dat_handler(_request(), {"pltvars": []})

    assert "<script>alert(1)</script>" not in form
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in form
    assert "&quot; onfocus=&quot;alert(1)" in form


def test_dat_request_errors_are_logged(monkeypatch, caplog):
    """Expected external service failures become a client-facing error."""

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def get(self, *_args, **_kwargs):
            raise requests.ConnectionError("connection failed")

    monkeypatch.setattr("iemweb.autoplot.index.requests.Session", Session)

    dat_handler(_request(), {"pltvars": []})
    assert "Dat request or json processing failed" in caplog.text


def test_dat_handler_does_not_hide_programming_errors(monkeypatch):
    """Unexpected errors from the HTTP layer are not disguised."""

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def get(self, *_args, **_kwargs):
            raise RuntimeError("unexpected failure")

    monkeypatch.setattr("iemweb.autoplot.index.requests.Session", Session)

    with pytest.raises(RuntimeError, match="unexpected failure"):
        dat_handler(_request(), {"pltvars": []})


@pytest.mark.parametrize(
    ("length", "starttime"),
    [
        ("nan", 1761500000000),
        ("inf", 1761500000000),
        (1, "nan"),
        (1, "inf"),
        (1, 10**1000),
    ],
)
def test_dat_label_handles_non_finite_attributes(length, starttime):
    """Invalid API measurements use safe fallback text in DAT labels."""
    label = compute_dat_label(
        {
            "event_id": "1",
            "wfo": "DMX",
            "efscale": "EF1",
            "length": length,
            "starttime": starttime,
        }
    )
    if length in ("nan", "inf"):
        assert label.endswith("0 miles")
    if starttime in ("nan", "inf") or (
        isinstance(starttime, int) and starttime > 10**20
    ):
        assert "????Z" in label


def test_get_timing_closes_connection_on_failure(monkeypatch):
    """The timing database connection closes even if fetching fails."""

    class Connection:
        closed = False

        def close(self):
            self.closed = True

    class Cursor:
        def execute(self, *_args):
            pass

        def fetchone(self):
            raise RuntimeError("fetch failed")

    connection = Connection()
    cursor = Cursor()
    monkeypatch.setattr(
        "iemweb.autoplot.index.get_dbconnc",
        lambda _database, **_kwargs: (connection, cursor),
    )

    with pytest.raises(RuntimeError):
        get_timing(1)
    assert connection.closed


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("nan", "0"),
        ("inf", "0"),
        ("-inf", "0"),
        ("not-a-number", "0"),
        ("", "0"),
        ("5", "5"),
    ],
)
def test_numeric_handler_uses_finite_default(value, expected):
    """Invalid and non-finite values fall back to the configured default."""
    result = numeric_handler(value, {"name": "value", "default": "0"})[0]
    assert result == expected


def test_numeric_handler_allows_empty_default():
    """An empty default remains usable after an invalid numeric value."""
    assert (
        numeric_handler("not-a-number", {"name": "value", "default": ""})[0]
        == ""
    )


def test_numeric_handler_rejects_non_finite_default():
    """A broken non-finite default is surfaced instead of returned."""
    with pytest.raises(ValueError, match="Numeric default"):
        numeric_handler("nan", {"name": "value", "default": "inf"})
