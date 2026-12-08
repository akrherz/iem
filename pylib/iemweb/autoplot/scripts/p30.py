"""
This chart presents the range between the warmest
high temperature and the coldest low temperature for a given month for
each year.  The bottom panel displays the range between those two values.
The black lines represent the simple averages of the data.
"""

import calendar
from datetime import date
from typing import Annotated

import numpy as np
import pandas as pd
from matplotlib.axes import Axes
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import NoDataFound
from pyiem.plot import figure
from sqlalchemy.engine import Connection

from iemweb.autoplot import ARG_STATION
from iemweb.autoplot.description import (
    MonthArg,
    PlotDescription,
    SelectArg,
    YearArg,
)
from iemweb.autoplot.params import AutoplotParams

PDICT = {"monthly": "Plot Single Month", "yearly": "Plot Entire Year"}


class Params(AutoplotParams):
    """Request parameters."""

    station: Annotated[str, ARG_STATION] = "IATAME"
    opt: Annotated[
        str,
        SelectArg(options=PDICT, label="Plot a Single Month or Entire Year?"),
    ] = "monthly"
    month: Annotated[
        int,
        MonthArg(label="Month to Plot:", default=lambda: date.today().month),
    ]
    year: Annotated[
        int,
        YearArg(label="Year to Highlight:", default=lambda: date.today().year),
    ]
    eyear: Annotated[
        int,
        YearArg(
            label="Last Year to Plot (inclusive):",
            default=lambda: date.today().year,
        ),
    ]


def get_description() -> PlotDescription:
    """Return a description of how to call this plotter."""
    return PlotDescription.from_model(
        Params, description=__doc__ or "", data=True, defaults={"_r": "96"}
    )


def plot_trailing(ax: Axes, df: pd.DataFrame, colname: str):
    """Plot some things"""
    vals = df[colname].to_numpy()
    trail = [np.mean(vals[i - 30 : i]) for i in range(30, len(vals))]
    ax.plot(df.index.values[30:], trail, lw=4, color="yellow", zorder=4)
    ax.plot(
        df.index[30:],
        trail,
        lw=1.5,
        color="red",
        zorder=5,
        label="Trailing 30yr",
    )
    ax.axhline(df[colname].mean(), lw=2, color="k", zorder=2, label="Avg")
    ax.text(
        df.index[-1] + 2,
        df[colname].mean(),
        f"{df[colname].mean():.0f}",
        ha="left",
        va="center",
    )


def real_plotter(ctx: Params, conn: Connection):
    """Go"""
    station = ctx.station
    month = ctx.month
    year = ctx.year
    params = {
        "station": station,
        "month": month,
        "eyear": ctx.eyear,
    }

    if ctx.opt == "monthly":
        df = pd.read_sql(
            sql_helper("""
        SELECT year,  max(high) as max_high,  min(low) as min_low
        from alldata where station = :station and month = :month and
        high is not null and low is not null
        and year <= :eyear GROUP by year
        ORDER by year ASC
        """),
            conn,
            params=params,
            index_col="year",
        )
    else:
        df = pd.read_sql(
            sql_helper("""
        SELECT year,  max(high) as max_high,  min(low) as min_low
        from alldata where station = :station and
        high is not null and low is not null
        and year <= :eyear GROUP by year
        ORDER by year ASC
        """),
            conn,
            params=params,
            index_col="year",
        )
    if df.empty:
        raise NoDataFound("No Data Found.")
    df["rng"] = df["max_high"] - df["min_low"]

    tt = calendar.month_name[month] if ctx.opt == "monthly" else "Yearly"
    title = f"{ctx.sname}\n{tt} Temperature Range (Max High - Min Low)"
    fig = figure(title=title, apctx=ctx)
    ax: list[Axes] = fig.subplots(3, 1, sharex=True)
    ax[0].scatter(df.index.to_numpy(), df["max_high"].to_numpy())
    if year in df.index:
        ax[0].scatter(
            year,
            df.loc[year, "max_high"],  # type: ignore
            marker="o",
            color="r",
            s=10,
        )
    plot_trailing(ax[0], df, "max_high")
    ax[0].grid(True)
    ax[0].set_ylabel("Max Temp °F")
    ax[0].set_xlim(df.index.min() - 1.5, df.index.max() + 1.5)
    ax[0].legend(ncol=2, loc=(0.0, -0.2))

    ax[1].scatter(df.index.values, df["min_low"])
    if year in df.index:
        ax[1].scatter(
            year,
            df.at[year, "min_low"],  # type: ignore
            marker="o",
            color="r",
            s=10,
        )
    plot_trailing(ax[1], df, "min_low")
    ax[1].grid(True)
    ax[1].set_ylabel("Min Temp °F")

    ax[2].scatter(df.index.values, df["rng"], zorder=1)
    plot_trailing(ax[2], df, "rng")
    if year in df.index:
        ax[2].scatter(
            year,
            df.at[year, "rng"],  # type: ignore
            marker="o",
            color="r",
            s=10,
        )
        ax[2].set_title(
            f"Year {year} [Hi: {df.at[year, 'max_high']} "
            f"Lo: {df.at[year, 'min_low']} Rng: {df.at[year, 'rng']}] "
            "Highlighted",
            color="r",
        )
    ax[2].set_ylabel("Temperature Range °F")
    ax[2].grid(True)

    return fig, df


def plotter(ctx: Params):
    with get_sqlalchemy_conn("coop") as conn:
        return real_plotter(ctx, conn)
