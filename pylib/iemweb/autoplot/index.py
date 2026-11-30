"""IEM Autoplot Frontend.

IEM_APPID 92
"""

import calendar
import math
import os
import pathlib
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from html import unescape
from typing import Annotated, Any
from urllib.parse import quote, unquote
from zoneinfo import ZoneInfo

import pandas as pd
import requests
from jinja2 import (
    Environment,
    FileSystemLoader,
    StrictUndefined,
    select_autoescape,
)
from markupsafe import Markup, escape
from pydantic import Field, ValidationError
from pyiem.database import get_dbconnc, get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import BadWebRequest
from pyiem.htmlgen import make_select, station_select
from pyiem.nws.vtec import VTEC_PHENOMENA, VTEC_SIGNIFICANCE
from pyiem.reference import state_names, ugc_state_names
from pyiem.templates.iem import TEMPLATE
from pyiem.util import LOG, get_properties, html_escape, utc
from pyiem.webutil import CGIModel, ensure_list, iemapp
from werkzeug.wrappers import Request

from iemweb.autoplot import FEMA_REGIONS
from iemweb.autoplot import data as autoplot_data
from iemweb.autoplot.meta import get_scriptmod_and_meta
from iemweb.autoplot.params import AutoplotParams
from iemweb.autoplot.reference import CMAPS, CSECTORS

sn_contig = state_names.copy()
for _sn in "AK HI PR VI GU AS MP".split():
    sn_contig.pop(_sn, None)
NETWORK_RE = re.compile(r"^[A-Z0-9_\-]+$")
DATE_RE = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2})$")
SDAY_RE = re.compile(r"^(\d{2})(\d{2})$")
DAT_GID_RE = re.compile(
    r"^\{[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}\}$"
)
DATETIME_RE = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2}) (\d{1,2})(\d{2})$")
HIGHCHARTS = "12.1.2"
OPENLAYERS = "7.5.1"

_templates = (
    Environment(
        loader=FileSystemLoader(pathlib.Path(__file__).parent / "templates"),
        autoescape=select_autoescape(["html", "htm", "xml", "j2"]),
        undefined=StrictUndefined,
    )
    .get_template("index.j2")
    .module.__dict__
)


class Schema(CGIModel):
    """See how we are called."""

    q: Annotated[int, Field(description="Autoplot number", ge=0, le=1_000)] = 0


def map_select_widget(network: str, name: str) -> str:
    """Generate the HTML for a wiz bang popup."""
    return f"""
&nbsp; <button type="button" id="button_{network}_{name}" data-state="0"
onClick="mapFactory('{network}', '{name}');"
aria-label="Show map for {network} {name}">Show Map</button>
<div style="display: none; width: 100%; height: 640px;"
 id="map_{network}_{name}_wrap">
<br />Click dot to select in form above. <strong>Key</strong>
<img src="/images/green_dot.svg" style="height: 15px;"> Online &nbsp;
<img src="/images/red_dot.svg" style="height: 15px;"> Offline<br />
<div style="width: 100%; height: 600px;" id="map_{network}_{name}"></div>
</div>
<div class="popup" id="popup_{network}_{name}" style="display: none;"></div>
"""


def filtervar_handler(request: Request, arg: dict, res: dict) -> str:
    """Handle the UI and processing for filtervar type."""
    form_name = arg["name"]
    value = request.args.get(form_name, arg["default"])
    comp_name = f"{form_name}_comp"
    t_name = f"{form_name}_t"
    comp_value = request.args.get(comp_name, arg.get("comp_default", "ge"))
    comp_opts = {
        "ge": "Greater than or equal to",
        "gt": "Greater than",
        "le": "Less than or equal to",
        "lt": "Less than",
        "eq": "Equal to",
        "ne": "Not equal to",
    }
    if comp_value not in comp_opts:
        comp_value = arg.get("comp_default", "ge")
    t_value = float(request.args.get(t_name, arg.get("t_default", 0)))
    res["pltvars"].append(f"{comp_name}:{comp_value}")
    res["pltvars"].append(f"{t_name}:{t_value}")

    element1 = make_select(form_name, value, arg["options"], showvalue=False)
    element2 = make_select(comp_name, comp_value, comp_opts, showvalue=False)
    element3 = f'<input type="text" name="{t_name}" value="{t_value}" />'

    return f"{element1} {element2} {element3}"


def networkselect_handler(value: str, arg: dict, res: dict) -> str:
    """Select a station from a given network."""
    if not isinstance(arg["network"], list):
        res["pltvars"].append(f"network:{arg['network']}")
    if not NETWORK_RE.match(value):
        raise BadWebRequest("Invalid network provided")
    return station_select(
        arg["network"],
        value,
        arg["name"],
        select_all=arg.get("all", False),
    ) + map_select_widget(str(arg["network"]), arg["name"])


def station_handler(value, arg: dict, request: Request, res, typ: str):
    """Generate HTML."""
    networks = {}
    netlim = ""
    if typ == "zstation":
        netlim = "WHERE id ~* 'ASOS'"
    elif typ == "station":
        netlim = "WHERE id ~* 'CLIMATE'"
    elif typ == "sid" and not arg.get("include_climodat"):
        netlim = "WHERE id !~* 'CLIMATE'"
    with get_sqlalchemy_conn("mesosite") as conn:
        dbres = conn.execute(
            sql_helper(
                "SELECT id, name from networks {netlim} ORDER by name ASC",
                netlim=netlim,
            )
        )
        for row in dbres:
            networks[row[0]] = row[1]
    # We could have two plus zstations
    networkcgi = "network"
    if arg["name"][-1].isdigit():
        networkcgi += arg["name"][-1]
    # get the default network set with this autoplot
    network = arg.get("network", "IA_ASOS")
    network = html_escape(request.args.get(networkcgi, network))
    if not NETWORK_RE.match(network):
        raise BadWebRequest("Invalid network provided")
    netselect = make_select(
        networkcgi, network, networks, jscallback="onNetworkChange"
    )
    select = station_select(network, value, arg["name"])
    res["pltvars"].append(f"{networkcgi}:{network}")
    return netselect + " " + select + map_select_widget(network, arg["name"])


def ugc_select(formname: str, state: str, ugc: str) -> str:
    """Generate a select for a given state."""
    sql = """
    with data as (
        select ugc, case when end_ts is not null then
        to_char(begin_ts, 'YYYY-mm-dd') || '-' || to_char(end_ts, 'YYYY-mm-dd')
        else null end as rng, name,
        row_number() OVER (PARTITION by ugc ORDER by end_ts nulls first)
        from ugcs where substr(ugc, 1, 2) = :state)
    select ugc, name, rng from data where row_number = 1
    order by name asc, ugc asc
    """
    ar = {}
    with get_sqlalchemy_conn("postgis") as conn:
        res = conn.execute(sql_helper(sql), {"state": state})
        for row in res:
            name = f"{row[1]} {'(Zone)' if row[0][2] == 'Z' else ''}"
            if row[2] is not None:
                name += f" {row[2]}"
            ar[row[0]] = name
    return make_select(formname, ugc, ar, cssclass="iemselect2")


def ugc_handler(name: str, value: str, request: Request):
    """Handle selection of UGCs."""
    privfield = f"_{name}_state"
    state = request.args.get(privfield, "IA")[:2]
    state_select = make_select(
        privfield, state, ugc_state_names, jscallback="onNetworkChange"
    )
    return f"{state_select} {ugc_select(name, state, value)}"


def vtec_ps_handler(request: Request, arg):
    """Handle VTEC Phenomena + Significance."""
    suffix = arg["name"]
    default_p, default_s = arg["default"].split(".")
    value = html_escape(request.args.get(f"phenomena{suffix}", default_p))
    s = make_select(f"phenomena{suffix}", value, VTEC_PHENOMENA)
    value = html_escape(request.args.get(f"significance{suffix}", default_s))
    s += make_select(f"significance{suffix}", value, VTEC_SIGNIFICANCE)
    return s


def cmap_handler(request: Request, value: str, arg: dict, res: dict) -> str:
    """Our fancy pants cmap handler."""
    reverse_on = request.args.get(f"{arg['name']}_r", "off") == "on"
    if value.endswith("_r"):
        value = value.replace("_r", "")
        reverse_on = True
    s = make_select(
        arg["name"],
        value,
        CMAPS,
        cssclass="cmapselect form-control-lg",
        showvalue=False,
    )
    checked = ' checked="checked"' if reverse_on else ""
    s += (
        f'&nbsp; <input type="checkbox" name="{arg["name"]}_r" '
        f'id="{arg["name"]}_r" value="on"{checked}> '
        f'<label for="{arg["name"]}_r">Reverse Colormap?</label>'
    )
    res["pltvars"].append(
        f"{arg['name']}:{unescape(value)}{'_r' if reverse_on else ''}"
    )
    return s


def datetypes_handler(arg, value):
    """Handle simple forms."""
    value = int(value)
    if arg["type"] == "month":
        items = zip(range(1, 13), calendar.month_name[1:], strict=False)
    elif arg["type"] in ["zhour", "hour"]:
        fmt = "%I %p" if arg["type"] == "hour" else "%H Z"
        items = zip(
            range(24),
            [utc(2000, 1, 1, hr).strftime(fmt) for hr in range(24)],
            strict=True,
        )
    elif arg["type"] == "day":
        items = zip(range(1, 32), range(1, 32), strict=False)
    else:
        vmin = arg.get("min", 1893)
        vmax = arg.get("max", utc().year)
        if value > (vmax + 1) or value < vmin:
            raise ValueError("Year value out of range")
        items = zip(range(vmin, vmax + 1), range(vmin, vmax + 1), strict=True)
    return make_select(arg["name"], value, dict(items), showvalue=False)


def sday_handler(value: str, arg: dict):
    """Handler for datetime instances."""
    dpname = f"datepicker_{arg['name']}"
    vmin = arg.get("min", "0101")
    vmax = arg.get("max", "1231")
    # validated Params hand us a date (year 2000), legacy URLs had yyyy-mm-dd
    if re.match(r"^\d{4}-\d{2}-\d{2}", value):
        value = f"{value[5:7]}{value[8:10]}"
    elif value.find("/") > -1:
        value = f"{value[5:7]}{value[8:10]}"
    if not SDAY_RE.match(value):
        raise BadWebRequest(f"Invalid sdate format {value}")

    return (
        f'<input type="text" id="{dpname}" autocomplete="off" class="apfp" '
        f'name="{arg["name"]}" '
        f'data-defaultDate="{value}" '
        f'data-minDate="{vmin}" '
        f'data-maxDate="{vmax}" '
        'data-sday="true" data-dateFormat="md">(mmdd)'
    )


def date_handler(value: str, arg: dict) -> str:
    """Handler for datetime instances."""
    dpname = f"datepicker_{arg['name']}"
    vmin = arg.get("min", "1893/1/1")
    vmax = arg.get("max", utc().strftime("%Y/%m/%d"))

    def _ymd(val: str):
        rectified = val.replace("-", "/")
        if not DATE_RE.match(rectified):
            raise BadWebRequest("Invalid date format")
        parts = [int(x) for x in rectified.split("/")]
        return f"{parts[0]:04d}/{parts[1]:02d}/{parts[2]:02d}"

    return (
        f'<input type="text" name="{arg["name"]}" id="{dpname}" '
        'class="apfp" data-dateFormat="Y/m/d" '
        f'data-defaultDate="{_ymd(value)}" value="{_ymd(value)}" '
        f'data-minDate="{_ymd(vmin)}" data-maxDate="{_ymd(vmax)}" '
        f'autocomplete="off"> (YYYY/mm/dd)'
    )


def datetime_handler(value: str, arg: dict) -> str:
    """Handler for datetime input.

    value has already been roundtripped through pydantic, so it should be
    safe at this point. The arg provided strings should be safe already by
    the programmer of the autoplot.
    """
    dpname = f"fp_{arg['name']}"
    vmax = arg.get("max", utc().strftime("%Y/%m/%d %H%M"))
    vmin = arg.get("min", "1893/01/01 0000")

    def _to_fp(val: str):
        """Convert to flatpickr format: Y/m/d Hi."""
        return val.replace("-", "/").replace(":", "")

    return (
        f'<input type="text" name="{arg["name"]}" id="{dpname}" class="apfp" '
        'data-enableTime="true" data-dateFormat="Y/m/d Hi" '
        f'data-defaultDate="{_to_fp(value)}" '
        f'data-minDate="{_to_fp(vmin)}" data-maxDate="{_to_fp(vmax)}" '
        'data-allowInput="true" data-time24hr="true" '
        'autocomplete="off"> (YYYY/mm/dd HH24MI)'
    )


def add_to_plotvars(value, request: Request, arg, res):
    """Add to our plotvars."""
    if value == "":
        return
    if arg["type"] == "vtec_ps":
        suffix = arg["name"]
        value = request.args.get(f"phenomena{suffix}", "SV")
        res["pltvars"].append(f"phenomena{suffix}:{value}")
        value = request.args.get(f"significance{suffix}", "W")
        res["pltvars"].append(f"significance{suffix}:{value}")
        return
    if arg["type"] == "cmap":
        return
    if isinstance(value, str | int | float):
        if isinstance(value, str):
            value = unescape(value)
        res["pltvars"].append(f"{arg['name']}:{value}")
    # Careful, datetime is a subclass of date
    elif isinstance(value, datetime):
        res["pltvars"].append(
            f"{arg['name']}:{value.strftime('%Y-%m-%d %H%M')}"
        )
    elif isinstance(value, date):
        res["pltvars"].append(f"{arg['name']}:{value.strftime('%Y-%m-%d')}")
    else:
        for val in value:
            res["pltvars"].append(f"{arg['name']}:{val}")


def set_cookie_networkselect(cookies, headers, arg, value):
    """Set a cookie with special logic for how stations are handled."""
    network = arg.get("network", "")
    name = f"{arg['name']}_{network}"
    # network could be a list of strings, if so, ignore it
    if not isinstance(network, str):
        return
    value = str(value)
    if value == unquote(cookies.get(name, "")):
        return
    headers.append(
        (
            "Set-Cookie",
            (
                f"{name}={quote(value, safe='')}; "
                "Path=/plotting/auto/; Max-Age=8640000"
            ),
        )
    )


def set_cookie(cookies, headers, name, value):
    """Optionally set a cookie in the response headers."""
    value = str(value)
    if value == unquote(cookies.get(name, "")):
        return
    headers.append(
        (
            "Set-Cookie",
            (
                f"{name}={quote(value, safe='')}; "
                "Path=/plotting/auto/; Max-Age=8640000"
            ),
        )
    )


def get_cookie_value(arg, cookies):
    """Some custom cruft here."""
    if arg["type"] in ["state", "csector"]:
        value = cookies.get(arg["name"])
        return unquote(value) if value is not None else None
    if arg["type"] == "networkselect":
        value = cookies.get(f"{arg['name']}_{arg['network']}")
        return unquote(value) if value is not None else None
    return None


def get_timing(apid: int) -> int:
    """Get a timing sample."""
    pgconn, cursor = get_dbconnc("mesosite", rw=False)
    timing = -1
    try:
        cursor.execute(
            "SELECT avg(timing)::int from autoplot_timing where appid = %s "
            "and valid > (now() - '7 days'::interval)",
            (apid,),
        )
        row = cursor.fetchone()
        if row:
            timing = row["avg"]
    finally:
        pgconn.close()
    return timing if timing is not None else -1


def compute_dat_label(attribs: dict) -> str:
    """This is suboptimal."""
    event_id = attribs.get("event_id", "")
    wfo = attribs.get("wfo", "")
    efscale = attribs.get("efscale", "")
    try:
        length = float(attribs.get("length", 0))
    except (OverflowError, TypeError, ValueError):
        length = 0.0
    if not math.isfinite(length):
        length = 0.0
    try:
        starttime = float(attribs.get("starttime", "NaN"))
        if not math.isfinite(starttime):
            raise ValueError("non-finite starttime")
        sts = pd.Timestamp(starttime / 1000, unit="s", tz="UTC")
        stime = f"{sts:%H%M}Z"
    except (OverflowError, TypeError, ValueError):
        stime = "????Z"
    return f"{wfo} {efscale} {event_id} {stime} {length:.0f} miles"


def dat_handler(request: Request, res: dict) -> str:
    """Generate the Damage Assessment Tool form."""
    dt = request.args.get("dat", "2024/05/21")
    gid = request.args.get("datglobalid", "")
    # Ensure that gid looks like a guid
    if not DAT_GID_RE.fullmatch(gid):
        gid = "{495DE596-B299-41FE-9C90-13C87E43FE0B}"
    res["pltvars"].append(f"datglobalid:{gid}")
    # Query DAT for the list of events
    ss = '<select name="datglobalid">\n'
    try:
        sts = datetime.strptime(
            "2024/05/21" if dt == "" else dt, "%Y/%m/%d"
        ).replace(tzinfo=ZoneInfo("UTC"))
    except ValueError as exp:
        raise BadWebRequest("Invalid date format for dat") from exp
    ets = sts + timedelta(hours=36)
    url = (
        "https://services.dat.noaa.gov/arcgis/rest/services/"
        "nws_damageassessmenttoolkit/DamageViewer/FeatureServer/1/query?"
        "f=json&returnGeometry=false&outFields=*&"
        "geometryType=esriGeometryPolyline&"
        f"time={sts:%s}000%2C{ets:%s}000"
    )
    datjson = {}
    try:
        with requests.Session() as client:
            resp = client.get(url, timeout=30)
            resp.raise_for_status()
            datjson = resp.json()
    except (requests.RequestException, ValueError) as exp:
        LOG.warning("Dat request or json processing failed: %s", exp)
    for feat in datjson.get("features", []):
        _globalid = feat["attributes"]["globalid"]
        globalid = html_escape(_globalid)
        label = html_escape(compute_dat_label(feat["attributes"]))
        ss += (
            f'<option value="{globalid}" '
            f"{'selected' if _globalid == gid else ''}>"
            f"{label} </option>\n"
        )
    ss += "</select>"
    return (
        f'<input type="text" name="dat" id="dat" autocomplete="off" '
        f'value="{dt}" '
        'class="apfp" data-enableTime="false" data-dateFormat="Y/m/d" '
        'data-allowInput="true" data-mindate="2001/01/01" data-onc="true" '
        f'data-defaultDate="{dt}" data-maxDate="{utc():%Y-%m-%d}"> '
        f"(YYYY/mm/dd) &nbsp; {ss}"
    )


def numeric_handler(value: str, arg: dict) -> tuple[str, str]:
    """Generate the HTML form."""
    try:
        number = float(value) if value != "" else None
    except (TypeError, ValueError, OverflowError):
        number = None
    if number is None or not math.isfinite(number):
        value = arg["default"]
        try:
            number = float(value) if value != "" else None
        except (TypeError, ValueError, OverflowError):
            number = None
        if number is not None and not math.isfinite(number):
            raise ValueError("Numeric default must be finite")
    if number is not None and (
        ("gt" in arg and number <= arg["gt"])
        or ("lt" in arg and number >= arg["lt"])
    ):
        value = arg["default"]

    return value, (
        f'<input type="text" name="{arg["name"]}" size="60" value="{value}">'
    )


def determine_format(request: Request, meta: dict) -> str:
    """Figure out the format for this request."""
    fmt = request.args.get("_fmt")
    if fmt is None:
        if meta.get("highcharts", False):
            fmt = "js"
        elif meta.get("report", False) and meta.get("nopng", False):
            fmt = "text"
        else:
            fmt = "png"

    return fmt


def process_arguments(
    params: AutoplotParams,
    request: Request,
    meta: dict,
    headers: list[tuple[str, str]],
    res: dict,
) -> str:
    """Figure out the arguments."""
    formhtml = ""
    for arg in meta["arguments"]:
        form = ""
        if arg.get("multiple", False):
            value = ensure_list(params, arg["name"])
        else:
            value = params.get(
                arg["name"], get_cookie_value(arg, request.cookies)
            )
        if isinstance(value, str):
            value = html_escape(value)
            # Avoid situation of the Cookie having _ALL set and this form
            # entry not supporting _ALL
            if value == "_ALL" and not arg.get("all", False):
                value = None
        if value is None:
            value = str(arg["default"])
        if arg["type"] in ["zstation", "sid", "station"]:
            form = station_handler(value, arg, request, res, arg["type"])
        elif arg["type"] == "ugc":
            form = ugc_handler(arg["name"], str(value), request)
        elif arg["type"] == "networkselect":
            set_cookie_networkselect(request.cookies, headers, arg, value)
            form = networkselect_handler(str(value), arg, res)
        elif arg["type"] == "filtervar":
            form = filtervar_handler(request, arg, res)
        elif arg["type"] == "phenomena":
            form = make_select(arg["name"], value, VTEC_PHENOMENA)
        elif arg["type"] == "significance":
            form = make_select(arg["name"], value, VTEC_SIGNIFICANCE)
        elif arg["type"] == "vtec_ps":
            form = vtec_ps_handler(request, arg)
        elif arg["type"] == "state":
            sn = state_names if arg.get("contiguous") is None else sn_contig
            if value not in sn:
                value = "IA"
            form = make_select(arg["name"], value, sn)
        elif arg["type"] == "csector":
            set_cookie(request.cookies, headers, arg["name"], value)
            form = make_select(arg["name"], value, CSECTORS, showvalue=False)
        elif arg["type"] == "cmap":
            form = cmap_handler(request, str(value), arg, res)
        elif arg["type"] == "fema":
            form = make_select(arg["name"], value, FEMA_REGIONS)
        elif arg["type"] == "text":
            # NOTE XSS is handled within pyiem
            form = (
                f'<input type="text" name="{arg["name"]}" size="60" '
                f'value="{value}">'
            )
        elif arg["type"] in ["int", "float"]:
            value, form = numeric_handler(str(value), arg)
        elif arg["type"] in ["month", "zhour", "hour", "day", "year"]:
            try:
                form = datetypes_handler(arg, int(str(value)))
            except ValueError as exp:
                raise BadWebRequest("Invalid value provided") from exp
        elif arg["type"] == "select":
            form = make_select(
                arg["name"],
                value,
                arg["options"],
                multiple=arg.get("multiple", False),
                showvalue=arg.get("showvalue", False),
            )
        elif arg["type"] == "datetime":
            form = datetime_handler(str(value), arg)
        elif arg["type"] == "date":
            form = date_handler(str(value), arg)
        elif arg["type"] == "sday":
            form = sday_handler(str(value), arg)
        elif arg["type"] == "dat":
            form = dat_handler(request, res)
        # Handle the fun that is having it be optional
        if arg.get("optional", False):
            opton = request.args.get(f"_opt_{arg['name']}") == "on"
            # prepend
            form = (
                '<input class="optcontrol" '
                f'{"checked" if opton else ""} type="checkbox" '
                f'value="on" name="_opt_{arg["name"]}">'
                f'<div id="_opt_{arg["name"]}" style="display: '
                f'{"block" if opton else "none"};">{form}</div>'
            )
            if opton:
                add_to_plotvars(value, request, arg, res)
        else:
            add_to_plotvars(value, request, arg, res)
        formhtml += (
            f'<div class="row align-items-center apdiv">'
            f'<div class="col-sm-4">'
            f'<label class="form-label fw-semibold mb-0">'
            f"{arg['label']}</label>"
            f"</div>"
            f'<div class="col-sm-8">'
            f"{form}"
            f"</div></div>"
            "\n"
        )
    return formhtml


def add_content_to_res(fmt: str, apid: int, res: dict):
    """Add content to the response based on the format specified by `fmt`."""
    imguri = res["imguri"]
    if fmt == "text":
        iburl = get_properties().get(
            "internal.baseurl", "http://mesonet.agron.iastate.edu"
        )
        try:
            resp = requests.get(
                f"{iburl}{res['imguri']}.txt",
                timeout=300,
            )
            resp.raise_for_status()
            content = resp.text
        except requests.RequestException as exp:
            LOG.warning(
                "Got exception from %s.txt generating text: %s",
                res["imguri"],
                exp,
            )
            content = "Exception encountered generating text"
        res["image"] = Markup("<pre>\n{}</pre>").format(content)
    elif fmt == "js":
        res["image"] = Markup(
            '<div id="ap_container" style="width:100%;height:400px;">'
            "</div>"
            '<div id="ap_container_controls"></div>'
        )
        res["extrascripts"] += _templates["highcharts_scripts"](
            HIGHCHARTS, imguri
        )
    elif fmt == "maptable":
        res["image"] = Markup(
            '<div class="iem-maptable row" '
            'data-geojson-src="{}.geojson"></div>'
        ).format(imguri)
        res["headextra"] += _templates["maptable_head"]()
        res["extrascripts"] += _templates["maptable_scripts"]()
    elif fmt in ["png", "svg"]:
        timing_secs = get_timing(apid) + 1
        res["image"] = _templates["chart"](imguri, fmt, timing_secs)
    elif fmt == "pdf":
        res["image"] = _templates["pdf"](imguri, fmt)


def add_boilerplate_to_res(
    fmt: str, meta: dict, res: dict, apid: int, formhtml: str
) -> None:
    """Add form items that are boilerplate."""
    imguri = res["imguri"]
    opts = {
        "png": "Chart Image (.PNG)",
        "svg": "Scalable Vector Graphic (.SVG)",
        "pdf": "Portable Document Format (.PDF)",
    }
    if meta.get("report"):
        opts["text"] = "Plain Text"
    if meta.get("highcharts"):
        opts["js"] = "Interactive Chart"
    if meta.get("maptable"):
        opts["maptable"] = "Interactive Map + Table"
    sel = make_select("_fmt", fmt, opts, showvalue=False)
    formhtml = formhtml + (
        '<div class="row align-items-center apdiv">'
        '<div class="col-sm-4">'
        '<label class="form-label fw-semibold mb-0">'
        "Select Output Format:</label></div>"
        f'<div class="col-sm-8">{sel}</div></div>'
    )

    # Widget HTML is assembled by process_arguments and make_select.
    res["formhtml"] = _templates["form"](
        apid, Markup(formhtml), res["nassmsg"]
    )
    report, data, maptable, raster = (
        meta.get("report"),
        meta.get("data"),
        meta["maptable"],
        meta.get("raster"),
    )
    if report or data or maptable or raster:
        downloads = _templates["downloads"](
            imguri, report, data, maptable, raster
        )
        if report:
            res["dataextra"] = downloads
        else:
            res["dataextra"] += downloads
    res["issues"] = _templates["issues"]()


def generate_form(
    apid: int, request: Request, headers: list[tuple[str, str]]
) -> dict:
    """Generate out the form, oh boy!"""
    res = {
        "title": "IEM Autoplot",
        "nassmsg": "",
        "description": "",
        "imguri": f"/plotting/auto/plot/{apid}/",
        "pltvars": [],
        "formhtml": "",
        "image": "",
        "extrascripts": "",
        "headextra": "",
        "dataextra": "",
        "issues": "",
        "frontend": None,
    }
    if apid == 0:
        return res
    scriptmod, meta = get_scriptmod_and_meta(apid)
    # Arguments declared multiple stay lists, others collapse to a scalar
    multi = {
        arg["name"] for arg in meta["arguments"] if arg.get("multiple", False)
    }
    data = {
        key: vals if key in multi or len(vals) > 1 else vals[0]
        for key, vals in request.args.to_dict(flat=False).items()
    }
    try:
        params = scriptmod.Params.model_validate(data)
    except ValidationError as exp:
        raise BadWebRequest(f"Invalid parameters: {exp}") from exp
    fmt = determine_format(request, meta)
    res["title"] = f"{apid}. {meta['title']}"
    res["frontend"] = meta.get("frontend")
    if meta.get("description"):
        # Descriptions are authored HTML from the autoplot modules.
        res["description"] = Markup(meta["description"])
    if meta.get("nass") is not None:
        res["nassmsg"] = Markup("""
<p><div class="alert alert-warning">This data presentation utilizes the
        <a href="http://quickstats.nass.usda.gov/">USDA NASS Quickstats</a>.
        This presentation is not endorsed nor certified by USDA.
</div></p>
        """)
    formhtml = process_arguments(params, request, meta, headers, res)
    if request.args.get("_cb", "") == "1":
        res["pltvars"].append("_cb:1")
    res["imguri"] += "::".join(res["pltvars"]).replace("/", "-")
    if request.args.get("_wait", "") != "yes":
        add_content_to_res(fmt, apid, res)

    add_boilerplate_to_res(fmt, meta, res, apid, formhtml)
    return res


def features_for_id(res: dict, apid: int):
    """List out features for this given plotid."""
    if apid < 1:
        return ""
    s = """
<h3>IEM Daily Features using this plot</h3>
<p>The IEM Daily Features found on this website often utilize plots found
on this application.  Here is a listing of features referencing this
plot type.</p>
<ul>
    """
    with get_sqlalchemy_conn("mesosite") as conn:
        extra = ""
        params: dict[str, Any] = {"appurl": f"q={apid}(&|$)"}
        if res["frontend"]:
            extra = " or strpos(appurl, :fe) = 1"
            params["fe"] = res["frontend"]
        # careful here as we use US Central Time for dates
        df = pd.read_sql(
            sql_helper(
                "select date(valid at time zone 'America/Chicago') as dt, "
                "title from feature "
                "WHERE (substr(appurl, 1, 14) = '/plotting/auto' and "
                " appurl ~* :appurl) {extra} and valid < now() "
                "ORDER by valid DESC",
                extra=extra,
            ),
            conn,
            params=params,
            parse_dates=[
                "dt",
            ],
            index_col="dt",
        )
    for dt, row in df.iterrows():
        s += (
            f'<li><strong><a href="/onsite/features/cat.php?'
            f'day={dt:%Y-%m-%d}">'
            f"{dt:%d %b %Y}</a></strong>: {escape(row['title'])}</li>\n"
        )
    s += "</ul>"
    return Markup(s)


def generate_autoplot_list(apid):
    """The select list of available autoplots."""
    s = (
        '<select id="chart-select" name="q" '
        'class="iemselect2 form-control-lg autoplot-chart-select" '
        'data-width="100%">'
        "\n"
    )
    for entry in autoplot_data["plots"]:
        s += f'<optgroup label="{escape(entry["label"])}">\n'
        for opt in entry["options"]:
            selected = ' selected="selected"' if opt["id"] == apid else ""
            s += (
                f'<option value="{escape(opt["id"])}"{selected}>'
                f"{escape(opt['label'])} (#{escape(opt['id'])})</option>\n"
            )
        s += "</optgroup>\n"

    s += "</select>\n"
    return Markup(s)


def generate_trending():
    """Build the trending list."""
    res = "<h3>Trending Autoplots over Past 6 Hours</h3>"
    res += '<table class="table table-striped table-bordered">\n'
    res += "<tr><th>Plot</th><th>Requests</th></tr>\n"
    try:
        # This is external API, so no need for internal routing
        data = requests.get(
            (
                "http://mesonet.agron.iastate.edu"
                "/api/1/iem/trending_autoplots.json"
            ),
            timeout=5,
        ).json()
        for entry in data["data"][:5]:
            label = "Unknown"
            for ap in autoplot_data["plots"]:
                if label != "Unknown":
                    break
                for opt in ap["options"]:
                    if opt["id"] == entry["appid"]:
                        label = opt["label"]
                        break
            appid = escape(entry["appid"])
            res += (
                f'<tr><td><a href="/plotting/auto/?q={appid}">'
                f"#{appid}. {escape(label)}</a></td>"
                f"<td>{entry['count']:,}"
                "</td></tr>\n"
            )
    except Exception as exp:
        LOG.exception(exp)
        res += '<tr><th colspan="2">Failed to Load</th></tr>'
    res += "</table>"
    return Markup(res)


def generate_overview(apid):
    """If we don't have an apid set (==0), then fill in the overview."""
    if apid > 0:
        return ""
    fn = "/mesonet/share/pickup/autoplot/overview.html"
    if not os.path.isfile(fn):
        LOG.warning(f"{fn} is missing")
        return ""
    # The overview is a pre-rendered HTML file maintained by the application.
    content = pathlib.Path(fn).read_text(encoding="utf8")
    return Markup(f"""
<div class="row">
    <div class="col-md-6">
<h1>Visual Overview of All Autoplots</h1>
<p>Below you will find an example resulting image from each of the autoplots
available.  Click on the image or title to navigate to that autoplot. These are
grouped into sections as they also appear grouped in the dropdown selection
box above.</p>
    </div>
    <div class="col-md-6">
    {generate_trending()}
    </div>
</div>


    {content}
    """)


def generate(apid: int, request: Request, headers):
    """Return a dict of things for the template engine."""
    res = generate_form(apid, request, headers)
    return {
        "title": res["title"],
        "content": _templates["page"](
            generate_autoplot_list(apid),
            res,
            features_for_id(res, apid),
            generate_overview(apid),
        ),
        "jsextra": _templates["scripts"](OPENLAYERS, res["extrascripts"]),
        "headextra": _templates["head"](OPENLAYERS, res["headextra"]),
    }


@iemapp(parse_times=False, schema=Schema, allowed_as_list=["ltype"])
def application(environ: dict, start_response: Callable) -> bytes:
    """mod-wsgi handler."""
    request = Request(environ)
    headers = [("Content-type", "text/html")]
    query: Schema = environ["_cgimodel_schema"]
    tdict = generate(query.q, request, headers)
    payload = TEMPLATE.render(tdict).encode("utf-8")
    start_response("200 OK", headers)
    # iemapp rectifies this response for mod_wsgi
    return payload
