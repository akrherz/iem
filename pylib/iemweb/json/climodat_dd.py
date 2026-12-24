""".. title:: Climodat Degree Days service with GFS/NDFD forecast

Return to `API Services </api/#json>`_

Documentation for /json/climodat_dd.py
--------------------------------------

This service emits some degree day data along with forecast from the most
recent GFS and NDFD model runs.  Note that the model forecast data does not
support archived usage.

Changelog
---------

- 2024-08-10: Initial documentation release and pydantic validation

Example Usage
-------------

Get the GDD data for Ames, Iowa from 2023-06-01 to 2023-06-10 with a base of
50 and ceiling of 86 degrees Fahrenheit.

https://mesonet.agron.iastate.edu/json/climodat_dd.py\
?station=IATAME&sdate=2023-06-01&edate=2023-06-10&gddbase=50&gddceil=86

"""

import json
import os
from datetime import date, datetime, timedelta
from typing import Annotated

import numpy as np
from metpy.units import units
from pydantic import Field
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import IncompleteWebRequest
from pyiem.grid.nav import get_nav
from pyiem.meteorology import gdd as calc_gdd
from pyiem.util import c2f, ncopen
from pyiem.web.fields import CALLBACK_FIELD
from pyiem.webutil import CGIModel, iemapp

from iemweb.util import json_response_dict


class Schema(CGIModel):
    """See how we are called."""

    callback: CALLBACK_FIELD = None
    edate: Annotated[
        date,
        Field(
            description="The end date for the period of interest.",
        ),
    ]
    gddbase: Annotated[
        int,
        Field(
            description="The base temperature for GDD computation.",
        ),
    ] = 50
    gddceil: Annotated[
        int,
        Field(
            description="The ceiling temperature for GDD computation.",
        ),
    ] = 86
    sdate: Annotated[
        date,
        Field(
            description="The start date for the period of interest.",
        ),
    ]
    station: Annotated[
        str,
        Field(
            description="The station identifier to query.",
            max_length=6,
            min_length=6,
        ),
    ]


def compute_taxis(ncvar):
    """Figure out our dates."""
    basets = datetime.strptime(ncvar.units[:21], "Days since %Y-%m-%d").date()
    return [basets + timedelta(days=val) for val in ncvar[:]]


def compute(taxis, highs, lows, gddbase, gddceil):
    """Sensibly compute gdds."""
    res = []
    total = 0
    vals = calc_gdd(
        units("degF") * highs, units("degF") * lows, gddbase, gddceil
    )
    for dt, val, high, low in zip(taxis, vals, highs, lows, strict=False):
        if np.ma.is_masked(val):
            continue
        total += val
        res.append(
            {"date": f"{dt:%Y-%m-%d}", "gdd": val, "high": high, "low": low}
        )
    return res, total


def run(station, sdate, edate, gddbase, gddceil) -> dict:
    """Do something"""
    with get_sqlalchemy_conn("coop") as conn:
        res = conn.execute(
            sql_helper("""
            WITH obs as (
                select sum(gddxx(:gddbase, :gddceil, high, low)) from alldata
                where station = :station and day >= :sdate and day <= :edate)
            select o.sum, st_x(t.geom) as lon, st_y(t.geom) as lat
            from obs o, stations t WHERE t.id = :station and sum is not null
            """),
            {
                "station": station,
                "sdate": sdate,
                "edate": edate,
                "gddbase": gddbase,
                "gddceil": gddceil,
            },
        )
        row = res.fetchone()
        if row is None:
            raise IncompleteWebRequest("No Data Found.")
        accum, lon, lat = [float(x) for x in row]
    data = json_response_dict(
        {
            "station": station,
            "sdate": f"{sdate:%Y-%m-%d}",
            "edate": f"{edate:%Y-%m-%d}",
            "gddbase": gddbase,
            "gddceil": gddceil,
            "accum": accum,
        }
    )
    idx, jdx = get_nav("IEMRE", "conus").find_ij(lon, lat)
    if idx is not None:
        for model in ["gfs", "ndfd"]:
            ncfn = f"/mesonet/data/iemre/{model}_current.nc"
            if not os.path.isfile(ncfn):
                continue
            with ncopen(ncfn) as nc:
                highs = c2f(nc.variables["high_tmpk"][:, jdx, idx] - 273.15)
                lows = c2f(nc.variables["low_tmpk"][:, jdx, idx] - 273.15)
                taxis = compute_taxis(nc.variables["time"])
                gdds, total = compute(taxis, highs, lows, gddbase, gddceil)
                if gdds:
                    data[model] = gdds
                    data[f"{model}_accum"] = total
                    data[f"{model}_sdate"] = f"{gdds[0]['date']}"
                    data[f"{model}_edate"] = f"{gdds[-1]['date']}"

    return data


def get_mckey(environ):
    """Get the memcache key."""
    return (
        f"/json/climodat_dd/{environ['station']}/{environ['sdate']}/"
        f"{environ['edate']}/{environ['gddbase']}/{environ['gddceil']}"
    )


@iemapp(
    help=__doc__,
    schema=Schema,
    memcachekey=get_mckey,
    memcacheexpire=32200,
    cache_control=32200,
)
def application(environ, start_response):
    """Answer request."""
    station = environ["station"]
    sdate = environ["sdate"]
    edate = environ["edate"]
    if edate < sdate:
        sdate, edate = edate, sdate
    gddbase = environ["gddbase"]
    gddceil = environ["gddceil"]

    res = run(station, sdate, edate, gddbase, gddceil)

    payload = json.dumps(res)
    start_response("200 OK", [("Content-type", "application/json")])
    return payload
