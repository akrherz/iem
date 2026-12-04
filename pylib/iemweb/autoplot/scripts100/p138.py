"""
This graph presents monthly average wind speed
values along with vector-averaged average wind direction.
"""

import calendar
from typing import Annotated

import pandas as pd
from metpy.calc import wind_components, wind_direction
from metpy.units import units as munits
from pyiem.database import get_sqlalchemy_conn
from pyiem.exceptions import NoDataFound
from pyiem.plot import figure_axes
from pyiem.util import convert_value, drct2text

from iemweb.autoplot.description import PlotDescription, SelectArg, ZStationArg
from iemweb.autoplot.params import AutoplotParams

UNITS = {"mph": "miles per hour", "kt": "knots", "mps": "meters per second"}
UNITCONV = {"mph": "miles / hour", "kt": "knot", "mps": "meter / second"}


class Params(AutoplotParams):
    """Request parameters."""

    zstation: Annotated[
        str, ZStationArg(network="IA_ASOS", label="Select Station:")
    ] = "AMW"
    units: Annotated[
        str, SelectArg(options=UNITS, label="Units of Average Wind Speed")
    ] = "mph"


def get_description() -> PlotDescription:
    """Return a description of how to call this plotter."""
    return PlotDescription.from_model(
        Params, description=__doc__ or "", data=True, cache=86400
    )


def plotter(ctx: Params):
    """Go"""
    station = ctx.zstation
    units = ctx.units
    with get_sqlalchemy_conn("asos") as conn:
        df = pd.read_sql(
            """
            select date_trunc('hour', valid at time zone 'UTC') as ts,
            avg(sknt) as sknt, max(drct) as drct from alldata
            WHERE station = %s and sknt is not null and drct is not null
            and report_type = 3 GROUP by ts
        """,
            conn,
            params=(station,),
            index_col=None,
        )
    if df.empty:
        raise NoDataFound("No Data Found.")
    sknt = munits("knot") * df["sknt"].to_numpy()
    drct = munits("degree") * df["drct"].to_numpy()
    df["u"], df["v"] = [
        x.to(munits("meter / second")).m for x in wind_components(sknt, drct)
    ]
    df["month"] = df["ts"].dt.month
    grp = df[["month", "u", "v", "sknt"]].groupby("month").mean()
    grp[f"u_{units}"] = convert_value(
        grp["u"].values, "meter / second", UNITCONV[units]
    )
    grp[f"v_{units}"] = convert_value(
        grp["v"].values, "meter / second", UNITCONV[units]
    )
    grp[f"sped_{units}"] = convert_value(
        grp["sknt"].values, "knot", UNITCONV[units]
    )
    grp["drct"] = wind_direction(
        munits("meter / second") * grp["u"].values,
        munits("meter / second") * grp["v"].values,
    ).m
    maxval = grp[f"sped_{units}"].max()
    title = (
        f"{ctx.sname} [{df['ts'].min().year}-{df['ts'].max().year}]\n"
        "Monthly Average Wind Speed and Vector Average Direction"
    )
    (fig, ax) = figure_axes(apctx=ctx, title=title)
    ax.barh(grp.index.values, grp[f"sped_{units}"].to_numpy(), align="center")
    ax.set_xlabel(f"Average Wind Speed [{UNITS[units]}]")
    ax.set_yticks(range(1, 13))
    ax.set_yticklabels(calendar.month_abbr[1:])
    ax.grid(True)
    ax.set_xlim(0, maxval * 1.2)
    for mon, row in grp.iterrows():
        ax.text(
            maxval * 1.1,
            mon,  # type: ignore
            drct2text(row["drct"]),
            ha="center",
            va="center",
            bbox=dict(color="white"),
        )
        val = row[f"sped_{units}"]
        ax.text(
            val * 0.98,
            mon,  # type: ignore
            f"{val:.1f}",
            ha="right",
            va="center",
            bbox=dict(color="white", boxstyle="square,pad=0.03"),
        )
    ax.set_ylim(12.5, 0.5)

    return fig, grp
