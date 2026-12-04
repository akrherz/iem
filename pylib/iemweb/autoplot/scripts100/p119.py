"""
This chart presents the accumulated frequency of a temperature threshold being
the first time observed or last time observed during the fall season. There is
a complexitiy to the last time metric as it is somewhat undefined as to when
the fall season ends and the next spring/summer season beings.  So life choices
are made here:</p>

<p>For <strong>first below</strong>, the first date that the temperature
happens is considered between 1 August and 31 May of the next year. This is
generally straight forward.</p>

<p>For <strong>last above</strong>, the last date that the temperature happens
is considered between 1 August and 31 December of the same year. This is
nebulous for temperature thresholds that are common throughout the cold
season. Caveat emptor.</p>

<p><a href="/plotting/auto/?q=120">Autoplot 120</a> is closely related to this
autoplot and presents the spring season values.</p>
"""

from datetime import date, datetime, timedelta
from typing import Annotated, Any

import matplotlib.dates as mdates
import numpy as np
import pandas as pd
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import NoDataFound
from pyiem.plot import figure_axes, get_cmap

from iemweb.autoplot import ARG_STATION
from iemweb.autoplot.description import IntArg, PlotDescription, SelectArg
from iemweb.autoplot.params import AutoplotParams

PDICT = {
    "era5land_soilt4_avg": "ERA5Land 0-7cm Avg Soil Temp",
    "era5land_soilt4_max": "ERA5Land 0-7cm Daily Max Soil Temp",
    "era5land_soilt4_min": "ERA5Land 0-7cm Daily Min Soil Temp",
    "low": "Low Temperature",
    "high": "High Temperature",
}
PDICT2 = {
    "first_below": "First Fall Temperature at or below Threshold",
    "last_above": "Last Fall Temperature at or above Threshold",
}


class Params(AutoplotParams):
    """Request parameters."""

    station: Annotated[str, ARG_STATION] = "IATAME"
    opt: Annotated[
        str, SelectArg(label="Which metric to compute?", options=PDICT2)
    ] = "first_below"
    var: Annotated[
        str, SelectArg(options=PDICT, label="Select variable to summarize:")
    ] = "low"
    t1: Annotated[int, IntArg(label="First Threshold (°F)")] = 32
    t2: Annotated[int, IntArg(label="Second Threshold (°F)")] = 28
    t3: Annotated[int, IntArg(label="Third Threshold (°F)")] = 26
    t4: Annotated[int, IntArg(label="Fourth Threshold (°F)")] = 22


def get_description() -> PlotDescription:
    """Return a description of how to call this plotter."""
    return PlotDescription.from_model(
        Params, description=__doc__ or "", data=True, report=True
    )


def plotter(ctx: Params):
    """Go"""
    opt = ctx.opt
    station = ctx.station
    bs = ctx["_nt"].sts[station]["archive_begin"]
    if bs is None:
        raise NoDataFound("Unknown metadata")
    thresholds = [ctx.t1, ctx.t2, ctx.t3, ctx.t4]
    # Ensure that thresholds are unique
    if len(thresholds) != len(set(thresholds)):
        raise NoDataFound("Thresholds need to be unique.")

    sz = 214 + 304
    df = pd.DataFrame(
        {
            "dates": pd.date_range("2000/08/01", "2001/05/31"),
            f"{thresholds[0]}cnts": 0,
            f"{thresholds[1]}cnts": 0,
            f"{thresholds[2]}cnts": 0,
            f"{thresholds[3]}cnts": 0,
        },
        index=range(214, sz),
    )
    df.index.name = "doy"

    mindates: list[datetime | None] = [None, None, None, None]
    maxdates: list[datetime | None] = [None, None, None, None]
    comp = "<=" if opt == "first_below" else ">="
    months = [8, 9, 10, 11, 12]
    quorum = 150
    if opt == "first_below":
        months = [8, 9, 10, 11, 12, 1, 2, 3, 4, 5]
        quorum = 300
    sent = "2099-01-01" if opt == "first_below" else "1800-01-01"
    vname = ctx.var
    if vname == "era5land_soilt4_avg":
        vname = "(era5land_soilt4_max + era5land_soilt4_min) / 2"
    with get_sqlalchemy_conn("coop") as conn:
        for i, base in enumerate(thresholds):
            # Find first dates by winter season
            df2 = pd.read_sql(
                sql_helper(
                    """
                select
                case when month > 7 then year + 1 else year end as winter,
                {oper}(
                case when {vname} {comp}
                :base then day else '{sent}'::date end) as date,
                count(*) from alldata
                WHERE station = :station and month = ANY(:months)
                GROUP by winter
            """,
                    oper="min" if opt == "first_below" else "max",
                    vname=vname,
                    comp=comp,
                    sent=sent,
                ),
                conn,
                params={"base": base, "station": station, "months": months},
                index_col=None,
                parse_dates=["date"],
            )
            if df2.empty:
                raise NoDataFound("No Data Found.")
            # Require quorum
            df2 = df2[df2["count"] > quorum]
            if df2.empty:
                raise NoDataFound("No Data Found.")
            df2["doy"] = np.nan
            for idx, row in df2.iterrows():
                if row["date"].year in [2099, 1800]:
                    continue
                jan1 = pd.Timestamp(row["winter"] - 1, 1, 1)
                doy = (row["date"] - jan1).days
                df2.at[idx, "doy"] = doy
                df.loc[doy:sz, f"{base}cnts"] += 1
            mindates[i] = df2.sort_values(
                "doy", ascending=True, na_position="last"
            ).iloc[0]["date"]
            # Ensure that all doys are filled in
            if df2["doy"].notna().all():
                maxdates[i] = df2.sort_values(
                    "doy", ascending=False, na_position="last"
                ).iloc[0]["date"]

            df[f"{base}freq"] = df[f"{base}cnts"] / len(df2.index) * 100.0
    explainer = (
        "On a certain date, what is the observed frequency that a given\n"
        "temperature threshold has been first observed by the given date."
    )
    if opt == "last_above":
        explainer = (
            "On a certain date, what is the observed frequency that a given\n"
            "temperature threshold has been observed for the last time."
        )
    res = (
        "# IEM Climodat https://mesonet.agron.iastate.edu/climodat/\n"
        f"# Report Generated: {date.today():%d %b %Y}\n"
        f"# Climate Record: {bs} -> {date.today()}\n"
        f"# Site Information: {ctx.sname}\n"
        "# Contact: Daryl Herzmann akrherz@iastate.edu 515.294.5978\n"
        f"# {PDICT[ctx.var]} exceedence probabilities\n"
        f"# {explainer}\n"
        f" DOY Date    {comp}{thresholds[0]}  {comp}{thresholds[1]}  "
        f"{comp}{thresholds[2]}  {comp}{thresholds[3]}\n"
    )
    fcols = [f"{s}freq" for s in thresholds]
    mindate: datetime | None = None
    maxdate: datetime | None = None
    for doy, row in df.iterrows():
        if doy % 2 != 0:  # type: ignore
            continue
        if row[fcols[3]] >= 100:
            if maxdate is None:
                maxdate = row["dates"] + timedelta(days=5)
            continue
        if row[fcols[0]] > 0 and mindate is None:
            mindate = row["dates"] - timedelta(days=5)
        res += (" %3s %s  %3i  %3i  %3i  %3i\n") % (
            row["dates"].strftime("%-j"),
            row["dates"].strftime("%b %d"),
            row[fcols[0]],
            row[fcols[1]],
            row[fcols[2]],
            row[fcols[3]],
        )
    if mindate is None:
        raise NoDataFound("Error found, try different thresholds.")
    if maxdate is None:
        maxdate = datetime(2001, 6, 1)

    byear = bs.year
    if ctx.var == "era5land_soilt4_avg":
        byear = max(1950, byear)
    title = ("Frequency of %s\n%s %s (%s-%s)") % (
        PDICT2[opt].replace("Temperature", PDICT[ctx.var]),
        station,
        ctx["_nt"].sts[station]["name"],
        byear,
        date.today().year,
    )
    (fig, ax) = figure_axes(title=title, apctx=ctx)
    # shrink the plot to make room for the table
    ax.set_position((0.1, 0.1, 0.6, 0.8))
    for base in thresholds:
        ax.plot(
            df["dates"].to_numpy(),
            df[f"{base}freq"].to_numpy(),
            label=f"{base}",
            lw=2,
        )

    ax.legend(loc="best")
    ax.set_xlim(mdates.date2num(mindate), mdates.date2num(maxdate))
    days = (maxdate - mindate).days
    dl = [1] if days > 120 else [1, 7, 14, 21]
    ax.xaxis.set_major_locator(mdates.DayLocator(dl))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%-d\n%b"))
    ax.grid(True)
    ax.set_yticks([0, 10, 25, 50, 75, 90, 100])
    ax.set_ylabel("Accumulated to Date Frequency [%]")

    # Create the cell text as an enpty list of 4 columns by 11 rows
    celltext = [[""] * 4 for _ in range(11)]
    cellcolors: list[list[Any]] = [["white"] * 4 for _ in range(11)]
    # create 12 jet colors to use to color the cells by month of the year
    colors = get_cmap("jet")(np.arange(12) / 12.0)
    # set the alpha to 0.5
    colors[:, -1] = 0.5

    # compute the dates for each threshold having 10 thru 90% frequency
    for i, (base, this_min_date, this_max_date) in enumerate(
        zip(thresholds, mindates, maxdates, strict=True)
    ):
        if df[f"{base}freq"].min() == 0 and this_min_date is not None:
            celltext[0][i] = this_min_date.strftime("%b %d\n%Y")
            cellcolors[0][i] = colors[this_min_date.month - 1]
        if df[f"{base}freq"].max() >= 100 and this_max_date is not None:
            celltext[-1][i] = this_max_date.strftime("%b %d\n%Y")
            cellcolors[-1][i] = colors[this_max_date.month - 1]

        for j, percent in enumerate(range(10, 100, 10), start=1):
            df2 = df[df[f"{base}freq"] >= percent]
            if df2.empty:
                continue
            row = df2.iloc[0]
            celltext[j][i] = row["dates"].strftime("%b %d")
            cellcolors[j][i] = colors[row["dates"].month - 1]

    ax2 = fig.add_axes((0.75, 0.1, 0.2, 0.75))
    # remove all the splines, but show the ylabel
    ax2.spines["top"].set_visible(False)
    ax2.spines["bottom"].set_visible(False)
    ax2.spines["left"].set_visible(False)
    ax2.spines["right"].set_visible(False)
    ax2.set_xticks([])
    ax2.set_yticks([])
    table = ax2.table(
        celltext,
        cellColours=cellcolors,
        colLabels=[f"{t} °F" for t in thresholds],
        rowLabels=[
            str(_x) for _x in ["Min", *list(range(10, 100, 10)), "Max"]
        ],
        loc="center",
    )
    # add some vertical padding to text in the table and keep the borders
    for cell in table.properties()["celld"].values():
        cell.set_height(0.08)

    fig.text(0.85, 0.85, "Percentile Dates", ha="center")

    return fig, df.reset_index(), res
