"""
This plot presents the frequency of having
a month's preciptation at or above some threshold.  This threshold
is compared against the long term climatology for the site and month. This
plot is designed to answer the question about reliability of monthly
precipitation for a period of your choice.
"""

import calendar
from datetime import date
from typing import Annotated

import numpy as np
import pandas as pd
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import NoDataFound
from pyiem.plot import figure_axes

from iemweb.autoplot import ARG_STATION
from iemweb.autoplot.description import IntArg, PlotDescription, YearArg
from iemweb.autoplot.params import AutoplotParams


class Params(AutoplotParams):
    """Request parameters."""

    station: Annotated[str, ARG_STATION] = "IATAME"
    syear: Annotated[
        int,
        YearArg(
            label="Enter Start Year:", default=lambda: date.today().year - 20
        ),
    ]
    eyear: Annotated[
        int,
        YearArg(
            label="Enter End Year (inclusive):",
            default=lambda: date.today().year,
        ),
    ]
    threshold: Annotated[int, IntArg(label="Threshold Percentage [%]:")] = 80


def get_description() -> PlotDescription:
    """Return a description of how to call this plotter."""
    return PlotDescription.from_model(
        Params, description=__doc__ or "", data=True
    )


def plotter(ctx: Params):
    """Go"""
    station = ctx.station
    syear = ctx.syear
    eyear = ctx.eyear
    threshold = ctx.threshold

    with get_sqlalchemy_conn("coop") as conn:
        df = pd.read_sql(
            sql_helper(
                """
    with months as (
      select year, month, p, avg(p) OVER (PARTITION by month) from (
        select year, month, sum(precip) as p from alldata
        where station = :station and year < extract(year from now())
        GROUP by year, month) as foo)

    SELECT month, sum(case when p > (avg * :thres / 100.0) then 1 else 0 end)
        as hits, count(*) as total
    from months WHERE year >= :sy and year < :ey
    GROUP by month ORDER by month ASC
    """
            ),
            conn,
            params={
                "station": station,
                "thres": threshold,
                "sy": syear,
                "ey": eyear,
            },
            index_col="month",
        )
    if df.empty:
        raise NoDataFound("Failed to find any data.")
    df["freq"] = df["hits"] / df["total"] * 100.0

    title = f"{ctx.sname} :: Monthly Precipitation Reliability"
    subtitle = (
        f"Period: {syear}-{eyear}, % of Months above {threshold}% "
        "of Long Term Avg"
    )
    (fig, ax) = figure_axes(title=title, subtitle=subtitle, apctx=ctx)

    ax.bar(df.index.values, df["freq"].to_numpy(), align="center")
    for month, row in df.iterrows():
        ax.text(
            month,  # type: ignore
            row["freq"] + 2,
            f"{row['freq']:.1f}%",
            bbox={"color": "white"},
            ha="center",
        )
    ax.set_xticks(np.arange(1, 13))
    ax.set_ylim(0, 100)
    ax.set_yticks(np.arange(0, 101, 10))
    ax.set_xticklabels(calendar.month_abbr[1:])
    ax.grid(True)
    ax.set_xlim(0.5, 12.5)
    ax.set_ylabel(f"Percentage of Months, n={df['total'].max():.0f} years")
    return fig, df
