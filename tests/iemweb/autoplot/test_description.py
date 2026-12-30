"""Test typed autoplot descriptions."""

import glob
import re
from datetime import date, datetime
from types import SimpleNamespace
from typing import Annotated

import pytest
from iemweb.autoplot import ARG_STATION
from iemweb.autoplot.autoplot import Schema, get_res_by_fmt, workflow
from iemweb.autoplot.context import get_autoplot_context
from iemweb.autoplot.description import (
    CSectorArg,
    IntArg,
    PlotDescription,
    SelectArg,
    YearArg,
    describe,
    normalize,
)
from iemweb.autoplot.meta import import_script
from iemweb.autoplot.params import AutoplotParams
from iemweb.autoplot.reference import CSECTORS
from pydantic import Field, ValidationError
from pyiem.exceptions import (
    BadWebRequest,
    IncompleteWebRequest,
    UnknownStationException,
)


def test_arg_to_dict_omits_defaults():
    """Unset optional fields do not leak into the legacy dict."""
    arg = IntArg(name="x", label="X", default=1, ge=0)
    assert arg.to_dict() == {
        "type": "int",
        "name": "x",
        "label": "X",
        "default": 1,
        "ge": 0,
    }


def test_description_to_dict():
    """Mixed typed and legacy dict arguments both come out as dicts."""
    desc = PlotDescription(
        description="hi",
        cache=60,
        plotmetadata=False,
        arguments=[
            SelectArg(name="a", label="A", default="x", options={"x": "X"}),
            {"type": "int", "name": "b", "label": "B", "default": 1},
        ],
    )
    res = desc.to_dict()
    assert res["cache"] == 60
    assert res["plotmetadata"] is False
    assert "data" not in res
    assert [a["name"] for a in res["arguments"]] == ["a", "b"]
    assert all(isinstance(a, dict) for a in res["arguments"])


def test_normalize_legacy_dict():
    """Legacy dicts are copied and their typed arguments converted."""
    legacy = {"description": "x", "arguments": [ARG_STATION]}
    res = normalize(legacy)
    assert res["arguments"][0]["type"] == "station"
    assert isinstance(legacy["arguments"][0], type(ARG_STATION))


def test_p1():
    """Test the converted pilot script."""
    res = describe(import_script(1))
    assert res["data"] is True
    assert res["arguments"][0]["name"] == "station"


def test_from_model():
    """Widgets derive from a params model, in field order."""

    class Params(AutoplotParams):
        a: Annotated[int, IntArg(label="A", ge=0)] = 3
        b: Annotated[int, YearArg(label="B")] = Field(
            default_factory=lambda: 7
        )
        c: Annotated[str | None, SelectArg(label="C", options={"x": "X"})] = (
            None
        )
        plain: int = 1

    res = PlotDescription.from_model(Params, description="d").to_dict()
    args = res["arguments"]
    assert [a["name"] for a in args] == ["a", "b", "c"]
    assert args[0] == {
        "type": "int",
        "name": "a",
        "label": "A",
        "default": 3,
        "ge": 0,
    }
    assert args[1]["default"] == 7
    assert args[2]["optional"] is True


def test_p1_params_roundtrip():
    """The typed context matches the legacy dict context."""
    mod = import_script(1)
    ctx = get_autoplot_context(
        {"station": "IA0200", "num1": "3", "dpi": "90"}, describe(mod)
    )
    params = mod.Params.model_validate(ctx)
    assert params.num1 == 3
    assert params.dpi == 90
    assert params.sname == ctx["_sname"] == params["_sname"]
    assert "year" in params
    assert "nope" not in params
    assert params.get("nope", 1) == 1
    params["_e"] = "x"
    assert params["_e"] == "x"
    # Extras from the context builder survive
    assert params["_nt"] is ctx["_nt"]


@pytest.mark.parametrize(
    "typ", ["int", "month", "zhour", "hour", "day", "year"]
)
@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "1e999"])
def test_non_finite_integer_context(typ, value):
    """Non-finite integer inputs are rejected as incomplete requests."""
    cfg = {"arguments": [{"type": typ, "name": "number", "default": 1}]}
    with pytest.raises(IncompleteWebRequest):
        get_autoplot_context({"number": value}, cfg)


def test_finite_integer_context():
    """Finite fractional integer inputs retain truncation toward zero."""
    cfg = {"arguments": [{"type": "int", "name": "number", "default": 1}]}
    assert get_autoplot_context({"number": "-2.9"}, cfg)["number"] == -2


@pytest.mark.parametrize(
    ("typ", "value", "expected"),
    [
        ("date", "2023-02-31", date(2023, 2, 28)),
        ("date", "2024-02-31", date(2024, 2, 29)),
        ("datetime", "2023-06-31 1234", datetime(2023, 6, 30, 12, 34)),
    ],
)
def test_context_rectifies_invalid_dates(typ, value, expected):
    """Date rectification clamps an invalid day to the end of the month."""
    cfg = {"arguments": [{"type": typ, "name": "when"}]}
    ctx = get_autoplot_context({"when": value}, cfg, rectify_dates=True)
    assert ctx["when"] == expected


def test_context_does_not_rectify_dates_by_default():
    """Invalid dates are rejected unless rectification is enabled."""
    cfg = {"arguments": [{"type": "date", "name": "when"}]}
    with pytest.raises(IncompleteWebRequest):
        get_autoplot_context({"when": "2023-02-31"}, cfg)


def test_non_finite_integer_returns_client_error(monkeypatch):
    """Non-finite integer input returns HTTP 400."""
    mod = SimpleNamespace(
        get_description=lambda: {
            "arguments": [{"type": "year", "name": "year", "default": 2022}]
        }
    )
    monkeypatch.setattr(
        "iemweb.autoplot.autoplot.import_script", lambda _: mod
    )
    monkeypatch.setattr("iemweb.autoplot.autoplot.error_log", lambda *_: None)
    status, content = workflow(
        SimpleNamespace(),
        {"REQUEST_URI": "/plotting/auto/plot/184"},
        Schema(p=184, fmt="txt", q="year:inf::_cb:1"),
    )
    assert status == "400 Bad Request"
    assert "inf" in str(content)


@pytest.mark.parametrize(
    "fn", glob.glob("pylib/iemweb/autoplot/scripts*/p*.py")
)
def test_all_scripts_describe(fn):
    """Every autoplot has plain-dict arguments and valid sector defaults."""
    m = re.search(r"p(\d+)\.py", fn)
    pidx = None
    if m:
        pidx = int(m.group(1))
    assert pidx is not None
    res = describe(import_script(pidx))
    assert isinstance(res["description"], str)
    assert all(isinstance(a, dict) for a in res["arguments"])
    for arg in res["arguments"]:
        if arg["type"] == "csector" and arg["default"] is not None:
            assert arg["default"] in CSECTORS


def test_optional_widget_keeps_widget_default():
    """An optional field is absent by default, but the widget has a default."""
    mod = import_script(92)
    arg = next(a for a in describe(mod)["arguments"] if a["name"] == "edate")
    assert arg["optional"] is True
    assert arg["default"] == date.today().strftime("%Y/%m/%d")


def test_p92_optional_roundtrip():
    """The optional date is absent unless provided, then a real date."""
    mod = import_script(92)
    cfg = describe(mod)
    params = mod.Params.model_validate(get_autoplot_context({}, cfg))
    assert params.edate is None
    assert "edate" not in params
    ctx = get_autoplot_context({"edate": "2025-02-03", "e": "yes"}, cfg)
    params = mod.Params.model_validate(ctx)
    assert params.edate == date(2025, 2, 3)
    assert params.e == "yes"


def test_p102_multiple_optional_networkselect():
    """Optional multi-select is a list when given, absent otherwise."""
    mod = import_script(102)
    cfg = describe(mod)
    args = {a["name"]: a for a in cfg["arguments"]}
    assert args["station"]["type"] == "networkselect"
    assert args["station"]["all"] is True
    assert args["ltype"]["multiple"] is True
    assert args["ltype"]["optional"] is True
    params = mod.Params.model_validate(get_autoplot_context({}, cfg))
    assert params.ltype is None
    ctx = get_autoplot_context({"ltype": ["TORNADO", "BOGUS"]}, cfg)
    params = mod.Params.model_validate(ctx)
    assert params.ltype == ["TORNADO"]
    assert params.station == "DMX"
    assert params["_nt"] is ctx["_nt"]


def test_p210_lazy_datetime_bounds_and_runtime_options():
    """Datetime defaults/bounds are lazy and select options are runtime."""
    mod = import_script(210)
    cfg = describe(mod)
    args = {a["name"]: a for a in cfg["arguments"]}
    assert args["ets"]["max"].endswith(" 2359")
    assert args["sts"]["default"].endswith("/01/01 0000")
    assert len(args["pil"]["options"]) > 10
    params = mod.Params.model_validate(get_autoplot_context({}, cfg))
    assert params.sts.month == 1
    assert params.cmap == "jet"


@pytest.mark.parametrize("sector", ["IA", "conus", "midwest"])
def test_csector_context_valid(sector):
    """Sector values survive context parsing and model validation."""
    mod = import_script(84)
    ctx = get_autoplot_context({"sector": sector}, describe(mod))
    assert mod.Params.model_validate(ctx).sector == sector


@pytest.mark.parametrize("sector", ["XX", "invalid", "ia", ""])
def test_csector_context_invalid(sector):
    """Unknown sectors do not reach the plotter."""
    mod = import_script(84)
    ctx = get_autoplot_context({"sector": sector}, describe(mod))
    with pytest.raises(ValidationError, match="Invalid sector for sector"):
        mod.Params.model_validate(ctx)


def test_csector_optional_alias_and_default():
    """Validate aliases and defaults while allowing absent optional sectors."""

    class Params(AutoplotParams):
        region: Annotated[str | None, CSectorArg(label="Sector")] = Field(
            default=None, alias="sector"
        )

    assert Params.model_validate({}).region is None
    assert Params.model_validate({"sector": "IA"}).region == "IA"
    with pytest.raises(ValidationError, match="Invalid sector for sector"):
        Params.model_validate({"sector": "XX"})

    class InvalidDefault(AutoplotParams):
        sector: Annotated[str, CSectorArg(label="Sector")] = "XX"

    with pytest.raises(ValidationError, match="Invalid sector for sector"):
        InvalidDefault.model_validate({})


def test_csector_rejected_by_plot_endpoint():
    """The plot endpoint rejects an invalid sector before plotting."""
    with pytest.raises(BadWebRequest, match="Invalid sector for sector"):
        get_res_by_fmt(84, "png", {"sector": "XX"})


@pytest.mark.parametrize(
    ("plot", "field", "station"),
    [
        (71, "zstation", "_ALL"),
        (71, "zstation", "_UNKNOWN"),
        (71, "zstation", "UNKNOWN"),
        (1, "station", "_UNKNOWN"),
        (250, "zstation1", "_UNKNOWN"),
        (208, "wfo", "_UNKNOWN"),
    ],
)
def test_unknown_station_rejected_by_plot_endpoint(
    monkeypatch, plot, field, station
):
    """Unknown station identifiers do not reach the plotter."""
    monkeypatch.setattr(
        "iemweb.autoplot.context.NetworkTable",
        lambda *_args, **_kwargs: SimpleNamespace(
            sts={name: {"name": name} for name in ("DSM", "AMW", "IATAME")}
        ),
    )
    mod = import_script(plot)
    monkeypatch.setattr(mod, "plotter", lambda _ctx: "plotted")
    with pytest.raises(UnknownStationException):
        get_res_by_fmt(plot, "png", {field: station})


def test_lowercase_network_rejected_by_plot_endpoint(monkeypatch):
    """Lowercase network IDs are rejected before fetching station metadata."""
    monkeypatch.setattr(
        "iemweb.autoplot.context.NetworkTable",
        lambda *_args, **_kwargs: pytest.fail(
            "invalid network must not reach NetworkTable"
        ),
    )
    with pytest.raises(BadWebRequest, match="Invalid network provided"):
        get_res_by_fmt(
            184,
            "xlsx",
            {"network": "iaclimate", "station": "IATDBQ"},
        )


def test_lowercase_station_rejected_by_plot_endpoint(monkeypatch):
    """Station identifiers are matched case-sensitively."""
    monkeypatch.setattr(
        "iemweb.autoplot.context.NetworkTable",
        lambda *_args, **_kwargs: SimpleNamespace(
            sts={"IATDBQ": {"name": "Des Moines"}}
        ),
    )
    with pytest.raises(UnknownStationException):
        get_res_by_fmt(
            184,
            "xlsx",
            {"network": "IACLIMATE", "station": "iatdbq"},
        )


@pytest.mark.parametrize(
    ("plot", "params", "expected"),
    [
        (71, {"zstation": "DSM"}, "DSM"),
        (50, {"station": "_ALL"}, "_ALL"),
        (208, {"wfo": "_ALL"}, "_ALL"),
        (250, {"zstation1": "DSM", "zstation2": "_OTHER"}, "_OTHER"),
    ],
)
def test_station_selection_reaches_plotter(
    monkeypatch, plot, params, expected
):
    """Known stations and supported all-office selections remain usable."""
    monkeypatch.setattr(
        "iemweb.autoplot.context.NetworkTable",
        lambda *_args, **_kwargs: SimpleNamespace(
            sts={"DSM": {"name": "DSM"}, "_OTHER": {"name": "Other"}}
        ),
    )
    mod = import_script(plot)
    field = next(iter(params))
    if "zstation2" in params:
        field = "zstation2"
    monkeypatch.setattr(mod, "plotter", lambda ctx: ctx[field])
    result, _meta = get_res_by_fmt(plot, "png", params)
    assert result[0] == expected


def test_unknown_second_station_rejected(monkeypatch):
    """Numbered station widgets validate against their own network table."""

    def network_table(network, **_kwargs):
        stations = (
            {"DSM": {"name": "DSM"}, "_ONLY_FIRST": {"name": "First"}}
            if network == "IA_ASOS"
            else {"OTHER": {"name": "Other"}}
        )
        return SimpleNamespace(sts=stations)

    monkeypatch.setattr("iemweb.autoplot.context.NetworkTable", network_table)
    mod = import_script(250)
    monkeypatch.setattr(mod, "plotter", lambda _ctx: "plotted")
    with pytest.raises(UnknownStationException):
        get_res_by_fmt(
            250,
            "png",
            {
                "zstation1": "DSM",
                "zstation2": "_ONLY_FIRST",
                "network2": "OTHER",
            },
        )


def test_unknown_station_returns_client_error(monkeypatch):
    """Unknown station requests produce a client error rather than a 500."""
    monkeypatch.setattr(
        "iemweb.autoplot.context.NetworkTable",
        lambda *_args, **_kwargs: SimpleNamespace(
            sts={"DSM": {"name": "DSM"}}
        ),
    )
    status, content = workflow(
        SimpleNamespace(),
        {"REQUEST_URI": "/plotting/auto/plot/71"},
        Schema(p=71, fmt="txt", q="zstation:_UNKNOWN::_cb:1"),
    )
    assert status == "400 Bad Request"
    assert content == "Unknown station provided."
