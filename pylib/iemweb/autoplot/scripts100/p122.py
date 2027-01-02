"""
A simple accounting of the number of days with a low temperature below the
given threshold or above the given threshold by year.
"""

from datetime import date
from typing import Annotated

import pandas as pd
from pyiem.database import get_sqlalchemy_conn
from pyiem.exceptions import NoDataFound

from iemweb.autoplot import ARG_STATION
from iemweb.autoplot.description import PlotDescription
from iemweb.autoplot.params import AutoplotParams


class Params(AutoplotParams):
    """Request parameters."""

    station: Annotated[str, ARG_STATION] = "IATAME"


def get_description() -> PlotDescription:
    """Return a description of how to call this plotter."""
    return PlotDescription.from_model(
        Params, description=__doc__ or "", data=True, report=True, nopng=True
    )


def plotter(ctx: Params):
    """Go"""
    station = ctx.station

    bs = ctx["_nt"].sts[station]["archive_begin"]
    if bs is None:
        raise NoDataFound("No data Found.")
    res = (
        "# IEM Climodat https://mesonet.agron.iastate.edu/climodat/\n"
        "# Report Generated: %s\n"
        "# Climate Record: %s -> %s\n"
        "# Site Information: %s\n"
        "# Contact Information: Daryl Herzmann akrherz@iastate.edu "
        "515.294.5978\n"
        "# Number of days exceeding given temperature thresholds\n"
        "# -20, -10, 0, 32 are days with low temperature at or below value\n"
        "# 50, 70, 80, 93, 100 are days with high temperature at or "
        "above value\n"
    ) % (
        date.today().strftime("%d %b %Y"),
        bs,
        date.today(),
        ctx.sname,
    )
    res += ("YEAR %4s %4s %4s %4s %4s %4s %4s %4s %4s\n") % (
        -20,
        -10,
        0,
        32,
        50,
        70,
        80,
        93,
        100,
    )
    with get_sqlalchemy_conn("coop") as conn:
        df = pd.read_sql(
            """SELECT year,
        sum(case when low <= -20 THEN 1 ELSE 0 END) as m20,
        sum(case when low <= -10 THEN 1 ELSE 0 END) as m10,
        sum(case when low <=  0 THEN 1 ELSE 0 END) as m0,
        sum(case when low <=  32 THEN 1 ELSE 0 END) as m32,
        sum(case when high >= 50 THEN 1 ELSE 0 END) as e50,
        sum(case when high >= 70 THEN 1 ELSE 0 END) as e70,
        sum(case when high >= 80 THEN 1 ELSE 0 END) as e80,
        sum(case when high >= 93 THEN 1 ELSE 0 END) as e93,
        sum(case when high >= 100 THEN 1 ELSE 0 END) as e100
        from alldata
        WHERE station = %s GROUP by year ORDER by year ASC
        """,
            conn,
            params=(station,),
            index_col=None,
        )

    for row in df.itertuples():
        res += (
            f"{row.year:4d} {row.m20:4d} {row.m10:4d} {row.m0:4d} "
            f"{row.m32:4d} {row.e50:4d} "
            f"{row.e70:4d} {row.e80:4d} {row.e93:4d} {row.e100:4d}\n"
        )

    return None, df, res
