"""
This chart displays the frequency of having
<strong>measurable</strong> precipitation reported by an ASOS site
and the air temperature
that was reported at the same time.  This chart makes an assumption
about the two values being coincident, whereas in actuality they may not
have been.
Month labels approximately align with the weeks, which may span years.
ISO week 53 is omitted from the histogram and average line, but retained in
the downloadable data. The average line uses temperature-bin midpoints.
"""

import calendar
from datetime import date, datetime
from typing import Annotated

import numpy as np
import pandas as pd
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import NoDataFound
from pyiem.plot import figure_axes, get_cmap

from iemweb.autoplot.description import (
    CmapArg,
    DateArg,
    PlotDescription,
    ZStationArg,
)
from iemweb.autoplot.params import AutoplotParams


class Params(AutoplotParams):
    """Request parameters."""

    zstation: Annotated[
        str, ZStationArg(label="Select Station:", network="IA_ASOS")
    ] = "AMW"
    on: Annotated[
        date | None,
        DateArg(
            default=f"{date.today():%Y/%m/%d}",
            min="1900/01/01",
            label="Overlay Obs for this Date:",
            optional=True,
        ),
    ] = None
    cmap: Annotated[str, CmapArg(label="Color Ramp:")] = "jet"


def get_description() -> PlotDescription:
    """Return a description of how to call this plotter."""
    return PlotDescription.from_model(
        Params, description=__doc__ or "", data=True
    )


def plotter(ctx: Params):
    """Go"""
    station = ctx.zstation
    with get_sqlalchemy_conn("asos") as conn:
        df = pd.read_sql(
            sql_helper("""
            SELECT extract(week from valid) as week, tmpf,
            date(valid at time zone :tzname) as date from
            alldata WHERE station = :station and
            p01i > 0.009 and tmpf is not null
            and report_type = 3
        """),
            conn,
            params={
                "station": station,
                "tzname": ctx["_nt"].sts[station]["tzname"],
            },
            index_col=None,
            parse_dates=["date"],
        )
    if df.empty:
        raise NoDataFound("No data found.")

    sts = datetime(2012, 1, 1)
    xticks = [int(sts.replace(month=i).strftime("%j")) for i in range(1, 13)]

    (fig, ax) = figure_axes(
        title=(
            f"{ctx.sname} "
            f"({df['date'].min():%Y-%m-%d} to {df['date'].max():%Y-%m-%d})"
        ),
        subtitle=("Temperature Frequency During Precipitation by Week"),
        apctx=ctx,
    )

    bins = np.arange(int(df["tmpf"].min()) - 5, int(df["tmpf"].max()) + 5, 2)
    H, xedges, yedges = np.histogram2d(
        df["week"].to_numpy(),
        df["tmpf"].to_numpy(),
        [np.arange(0.5, 54.5), bins],
    )
    rows = []
    for i, x in enumerate(xedges[:-1]):
        for j, y in enumerate(yedges[:-1]):
            rows.append(dict(tmpf=y, week=int(x + 0.5), count=H[i, j]))
    resdf = pd.DataFrame(rows)

    years = (df["date"].max().year - df["date"].min().year) + 1
    H = np.ma.array(H[:-1]) / float(years)
    H.mask = np.ma.where(H == 0, True, False)
    plot_edges = (xedges[:-1] - 0.5) * 7
    res = ax.pcolormesh(
        plot_edges,
        yedges,
        H.transpose(),
        cmap=get_cmap(ctx.cmap),
    )
    fig.colorbar(res, label="Hours per week per year")
    ax.set_xticks(xticks)
    ax.set_xticklabels(calendar.month_abbr[1:])
    ax.set_xlim(0, 366)

    y = np.ma.sum(H * ((yedges[:-1] + yedges[1:]) / 2), axis=1) / np.ma.sum(
        H, axis=1
    )

    if y.min() < 40:
        ax.axhline(32, ls="-.", color="r", lw=2)
        ax.text(180, 32, "32°F", ha="center", va="bottom", fontsize=14)
    centers = (plot_edges[:-1] + plot_edges[1:]) / 2
    ax.plot(centers, y, zorder=3, lw=3, color="w")
    ax.plot(centers, y, zorder=3, lw=1, color="k", label="Average")

    if ctx.on is not None:
        filtered = df[df["date"] == pd.Timestamp(ctx.on)]
        if not filtered.empty:
            ax.scatter(
                filtered["date"].dt.day_of_year,
                filtered["tmpf"],
                facecolor="r",
                edgecolor="k",
                s=70,
                zorder=4,
                label=f"Selected Date: {ctx.on}",
            )

    ax.legend(loc=2)

    ax.grid(True)
    ax.set_ylabel("Temperature [°F]")
    ax.set_xlabel("Binned by ISO Week, Month Labels Are Approximate")

    return fig, resdf
