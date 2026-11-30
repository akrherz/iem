"""Run a bunch of URLs through the autoplot system."""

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
    assert (
        'src="/plotting/auto/plot/1/label:A&amp;B&quot;quote.js"'
        in res["extrascripts"]
    )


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
    assert "&quot;" in res["image"]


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
        assert "&quot;" in res["dataextra"]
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
        "title": "Chart",
        "formhtml": '<form id="example"></form>',
        "description": "<p>Description</p>",
        "image": '<img id="theimage">',
        "dataextra": "<p>Downloads</p>",
        "issues": "<p>Issues</p>",
        "extrascripts": '<script src="/extra.js"></script>',
        "headextra": '<link href="/extra.css">',
    }
    monkeypatch.setattr(
        "iemweb.autoplot.index.generate_form", lambda *_args: res
    )
    monkeypatch.setattr(
        "iemweb.autoplot.index.features_for_id",
        lambda *_args: "<p>Features</p>",
    )
    monkeypatch.setattr(
        "iemweb.autoplot.index.generate_overview", lambda _: "<p>Overview</p>"
    )
    page = generate(1, _request(), [])
    soup = BeautifulSoup(page["content"], "html.parser")
    assert soup.select_one("#chart-select") is not None
    assert soup.select_one("#example") is not None
    assert soup.select_one("#theimage") is not None
    assert all(text in soup.get_text() for text in ("Features", "Overview"))
    assert 'src="/extra.js"' in page["jsextra"]
    assert 'href="/extra.css"' in page["headextra"]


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
