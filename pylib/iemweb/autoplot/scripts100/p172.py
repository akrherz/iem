"""
This chart presents year to date accumulated
variable for a station of your choice.  The year with the highest and
lowest accumulation is shown along with the envelop of observations and
long term average.  You can optionally plot up to three additional years
of your choice.</p>

<p>You can specify the start date (ignore the year) for when to start
the 365 day accumulation of precipitation.  The year shown is the year
for the start of the accumulation period.  For example, if you accumulate
after 1 October, the year 2020 would represent the period from 1 Oct 2020
to 30 Sep 2021.</p>

<p>Accumulating snowfall data is frought with peril, but this app will let
you do it!  The app has a tight requirement of no less than 3 days of
missing data for the year to be considered in the plot.</p>
"""

from datetime import date, timedelta
from typing import Annotated

import pandas as pd
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import NoDataFound
from pyiem.plot import figure_axes

from iemweb.autoplot import ARG_STATION
from iemweb.autoplot.description import (
    IntArg,
    PlotDescription,
    SDayArg,
    SelectArg,
    YearArg,
)
from iemweb.autoplot.params import AutoplotParams

PDICT = {
    "cdd": "Cooling Degree Days",
    "gdd": "Growing Degree Days",
    "hdd": "Heating Degree Days",
    "precip": "Precipitation",
    "snow": "Snow",
}
SQLCOL = {
    "cdd": "cdd(high, low, :base)",
    "gdd": "gddxx(:base, :ceil, high, low)",
    "hdd": "hdd(high, low, :base)",
    "precip": "precip",
    "snow": "snow",
}
TITLES = {
    "cdd": "Cooling Degree Days (base: %(base)s°F)",
    "gdd": "Growing Degree Days (base: %(base)s°F, ceil: %(ceil)s°F)",
    "hdd": "Heating Degree Days (base: %(base)s°F)",
    "precip": "Precipitation [inch]",
    "snow": "Snow [inch]",
}


class Params(AutoplotParams):
    """Request parameters."""

    station: Annotated[str, ARG_STATION] = "IATAME"
    var: Annotated[
        str, SelectArg(options=PDICT, label="Variable to accumulate?")
    ] = "precip"
    base: Annotated[int, IntArg(label="CDD/GDD/HDD Base Temperature °F")] = 50
    ceil: Annotated[int, IntArg(label="GDD Ceiling Temperature °F")] = 86
    year1: Annotated[
        int,
        YearArg(
            label="Additional Year to Plot:", default=lambda: date.today().year
        ),
    ]
    year2: Annotated[
        int | None,
        YearArg(
            label="Additional Year to Plot: (optional)",
            default=lambda: date.today().year - 1,
        ),
    ] = None
    year3: Annotated[
        int | None,
        YearArg(
            label="Additional Year to Plot: (optional)",
            default=lambda: date.today().year - 2,
        ),
    ] = None
    sdate: Annotated[
        date, SDayArg(label="Start Day of Year for Plot:", default="0101")
    ]
    edate: Annotated[
        date | None,
        SDayArg(
            label="End Day of Year for Plot:",
            default=lambda: f"{date.today():%m%d}",
        ),
    ] = None
    m: Annotated[
        int,
        IntArg(label="Number of missing days to allow before excluding year"),
    ] = 3


def get_description() -> PlotDescription:
    """Return a description of how to call this plotter."""
    return PlotDescription.from_model(
        Params, description=__doc__ or "", data=True
    )


def cull_missing(df: pd.DataFrame, dt: date, colname: str, missingdays: int):
    """Figure out which years need to go from the analysis."""
    incomplete_years = df.groupby("binyear").first()["sday"] != f"{dt:%m%d}"
    incomplete_years = incomplete_years[incomplete_years].index.tolist()
    if incomplete_years:
        df = df[~df["binyear"].isin(incomplete_years)]
    df2 = df[["binyear", colname]]
    nancounts = df2.groupby("binyear").agg(lambda x: x.isnull().sum())
    # cull anything with more than 3 days NaN
    df2 = nancounts[nancounts[colname] > missingdays]
    years = []
    if not df2.empty:
        years = list(df2.index.values)
    resdf = df[~df["binyear"].isin(years)]
    minyear = resdf["binyear"].min()
    # Prevent scary cullyears listing
    return resdf, list(filter(lambda x: x > minyear, years))


def plotter(ctx: Params):
    """Go"""
    station = ctx.station
    ab = ctx["_nt"].sts[station]["archive_begin"]
    if ab is None:
        raise NoDataFound("Unknown station metadata.")
    year1 = ctx.year1
    year2 = ctx.year2
    year3 = ctx.year3
    sdate = ctx.sdate
    with get_sqlalchemy_conn("coop") as conn:
        climo = pd.read_sql(
            sql_helper("""
            SELECT to_char(valid, 'mmdd') as sday, precip as cprecip,
            snow as csnow
            from ncei_climate91 where station = :stid ORDER by sday
            """),
            conn,
            params={"stid": ctx["_nt"].sts[station]["ncei91"]},
            index_col="sday",
        )
        df = pd.read_sql(
            sql_helper(
                """
            with obs as (
                SELECT day, {col} as {varname}, sday,
                case when sday >= :sday then year else year - 1 end as binyear
                from alldata WHERE station = :stid
            )
            SELECT day, binyear::int, {varname}, sday,
            row_number() OVER (PARTITION by binyear ORDER by day ASC) as row,
            sum({varname}) OVER (PARTITION by binyear ORDER by day ASC)
                as accum
            from obs ORDER by day ASC
        """,
                col=SQLCOL[ctx.var],
                varname=ctx.var,
            ),
            conn,
            params={
                "sday": sdate.strftime("%m%d"),
                "base": ctx.base,
                "ceil": ctx.ceil,
                "stid": station,
            },
            index_col="day",
        )
    if df.empty:
        raise NoDataFound("No data found!")
    # Truncate plot
    doy_trunc = 365
    today = ctx.get("edate", date.today())
    if ctx.edate is not None:
        today_doy = int(today.strftime("%j"))
        sdate_doy = int(sdate.strftime("%j"))
        offset = 0 if today_doy > sdate_doy else 365
        doy_trunc = today_doy + offset - sdate_doy
        df = df[df["row"] <= doy_trunc]

    df, cullyears = cull_missing(df, ctx.sdate, ctx.var, ctx.m)
    if df.empty:
        raise NoDataFound("No data found for variable.")
    if not climo.empty:
        df = df.join(climo, how="left", on="sday")

    extra = "" if doy_trunc == 365 else f" through {today.strftime('%-d %B')}"
    tt = TITLES[ctx.var] % ctx
    title = f"Accumulated {tt}{extra} after {sdate:%-d %B}"
    subtitle = f"{ctx.sname} ({df['binyear'].min()}-{date.today().year})"
    if cullyears:
        subtitle += (
            f", {len(cullyears)} years excluded due to missing > {ctx.m} days"
        )

    (fig, ax) = figure_axes(title=title, subtitle=subtitle, apctx=ctx)
    # Average
    jday = df[["row", "accum"]].groupby("row").mean()
    if jday.empty or len(jday.index) < 3:
        raise NoDataFound("No data found for variable.")
    jday.loc[df.index[-1], "accum"] = jday.iloc[-2]["accum"]
    if climo.empty:
        ax.plot(
            range(1, len(jday.index) + 1),
            jday["accum"],
            lw=2,
            zorder=5,
            color="k",
            label=f"Simple Average - {jday['accum'].iloc[-1]:.2f}",
        )

    # Min and Max
    jmin = df[["row", "accum"]].groupby("row").min()
    jmax = df[["row", "accum"]].groupby("row").max()
    ax.fill_between(
        range(1, len(jmin.index) + 1),
        jmin["accum"],
        jmax["accum"],
        zorder=2,
        color="tan",
    )

    # find max year
    plotted = []
    if doy_trunc not in df["row"].values.tolist():
        doy_trunc = df["row"].max()
    for year, color in zip(
        [
            df.at[df["accum"].idxmax(), "binyear"],
            df.at[df[df["row"] == doy_trunc]["accum"].idxmin(), "binyear"],
            year1,
            year2,
            year3,
        ],
        ["b", "brown", "r", "g", "purple"],
        strict=False,
    ):
        if year is None or year in plotted:
            continue
        plotted.append(year)
        df2 = df[df["binyear"] == year]
        if df2.empty:
            continue
        lastrow = df2.iloc[-1]
        extra = ""
        if (lastrow["row"] + 2) < doy_trunc:
            extra = f" to {df2.index.values[-1].strftime('%-d %b')}"
        labelyear = year
        if df2.index.values[0].year != df2.index.values[-1].year:
            labelyear = (
                f"{df2.index.values[0].year}-{df2.index.values[-1].year}"
            )
        ax.plot(
            range(1, len(df2.index) + 1),
            df2["accum"],
            label=f"{labelyear} - {lastrow['accum']:.2f}{extra}",
            color=color,
            lw=2,
        )
    # NCEI91 Climatology
    if not climo.empty and ctx.var in ["precip", "snow"]:
        # Pick some year out of the obs dataframe to accumulate the climo col
        year = df["binyear"].max() - 1
        df2 = df[df["binyear"] == year]
        acc = df2[f"c{ctx.var}"].cumsum()
        maxval = acc.max()
        ax.plot(
            range(1, len(acc.index) + 1),
            acc,
            label=f"NCEI91-20 - {maxval:.2f}",
            color="k",
            linestyle="--",
            lw=2,
        )

    ax.set_ylabel(tt)
    ax.grid(True)
    ax.legend(loc=2)
    xticks = []
    xticklabels = []
    for i in range(doy_trunc + 1):
        dt = sdate + timedelta(days=i)
        if dt.day != 1:
            continue
        xticks.append(i)
        xticklabels.append(dt.strftime("%b"))
    ax.set_xlim(0, doy_trunc + 1)
    ax.set_ylim(bottom=-0.1)
    ax.set_xticks(xticks)
    ax.set_xticklabels(xticklabels)

    return fig, df
