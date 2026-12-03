"""
Presents the simple daily climatology as computed by period of record data. If
you select a start date that is later than the end date, the plot will wrap
over 1 January.  In such a case, if you select certain years to plot, the year
will be from the start of the two year period that crosses 1 January.
"""

import operator
from datetime import date, datetime, timedelta
from typing import Annotated

import pandas as pd
from matplotlib.axes import Axes
from matplotlib.dates import DateFormatter, DayLocator
from matplotlib.figure import Figure
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import NoDataFound
from pyiem.plot import figure

from iemweb.autoplot import ARG_STATION
from iemweb.autoplot.description import (
    PlotDescription,
    SDayArg,
    SelectArg,
    YearArg,
)
from iemweb.autoplot.params import AutoplotParams
from iemweb.json.climodat_stclimo import Schema
from iemweb.json.climodat_stclimo import run as climodat_stclimo_run

PDICT = {
    "maxmin": "Daily Maximum / Minimums",
    "precip": "Daily Precipitation",
    "range": "Daily Range between High and Low",
    "means": "Daily Average High and Lows",
}


class Params(AutoplotParams):
    """Request parameters."""

    station: Annotated[str, ARG_STATION] = "IATAME"
    var: Annotated[str, SelectArg(options=PDICT, label="Which variable?")] = (
        "maxmin"
    )
    year1: Annotated[
        int | None,
        YearArg(
            label="Show observed values for year:",
            default=lambda: date.today().year,
        ),
    ] = None
    year2: Annotated[
        int | None,
        YearArg(
            label="Show observed values for year:",
            default=lambda: date.today().year - 1,
        ),
    ] = None
    sday: Annotated[
        date, SDayArg(label="Start Plot on Day of Year:", default="0101")
    ]
    eday: Annotated[
        date, SDayArg(label="End Plot on Day of Year:", default="1231")
    ]


def get_description() -> PlotDescription:
    """Return a description of how to call this plotter."""
    return PlotDescription.from_model(
        Params, description=__doc__ or "", data=True, report=True
    )


def do_year_overlay(
    df: pd.DataFrame,
    ctx: Params,
    ax: Axes,
    pname: str,
    color: str,
    crosses_jan1: bool,
):
    """Overlay the observed data for the given years."""
    plotvar: str = ctx.var
    year = ctx.get(pname)
    if year is None:
        return
    sts = date(year, ctx.sday.month, ctx.sday.day)
    ets = date(year, ctx.eday.month, ctx.eday.day)
    if crosses_jan1:
        ets = date(year + 1, ctx.eday.month, ctx.eday.day)

    with get_sqlalchemy_conn("coop") as conn:
        obs = pd.read_sql(
            sql_helper(
                """select day, year, high, low, precip, high - low as rng
            from alldata
            WHERE station = :station and day >= :sts and day <= :ets
            order by day ASC"""
            ),
            conn,
            parse_dates=[
                "day",
            ],
            params={"station": ctx.station, "sts": sts, "ets": ets},
        )
    if obs.empty:
        return
    obs["day"] = obs["day"].dt.date.map(lambda x: x.replace(year=2000))
    if crosses_jan1:
        obs.loc[obs["day"] >= ctx.eday, "day"] = obs.loc[
            obs["day"] >= ctx.eday, "day"
        ].map(lambda x: x.replace(year=1999))  # type: ignore
    lbl = f"{year}-{year + 1}" if crosses_jan1 else f"{year}"
    if plotvar == "precip":
        ax.bar(
            obs["day"].to_numpy(),
            obs["precip"].to_numpy(),
            color=color,
            align="center",
            label=f"Observed {lbl}",
            width=0.8,
            alpha=0.8,
        )
    elif plotvar == "range":
        ax.scatter(
            obs["day"].to_numpy(),
            obs["high"] - obs["low"],
            color=color,
            alpha=1,
            label=f"Observed {lbl}",
            s=50,
            zorder=5,
        )
    elif plotvar in ["maxmin", "means"]:
        ax.bar(
            obs["day"].to_numpy(),
            obs["high"] - obs["low"],
            bottom=obs["low"],
            color=color,
            align="center",
            label=f"Observed {lbl}",
            width=0.8,
            alpha=0.8,
        )
    combos = (
        ("high", "max_high", operator.ge),
        ("low", "min_low", operator.le),
    )
    if plotvar == "range":
        combos = (
            ("rng", "max_range", operator.ge),
            ("rng", "min_range", operator.le),
        )
    elif plotvar == "precip":
        combos = (("precip", "max_precip", operator.ge),)

    xs = []
    ys = []
    for _, row in obs.iterrows():
        ts = pd.Timestamp(row["day"])
        if ts not in df.index:
            continue
        dfrow = df.loc[ts]
        for col, dfcol, op in combos:
            if op(row[col], dfrow[dfcol]):
                xs.append(ts)
                ys.append(row[col])
    if xs:
        ax.scatter(
            xs,  # type: ignore
            ys,
            facecolor=color,
            edgecolor="yellow",
            alpha=0.8,
            s=50,
            zorder=5,
            label="Record",
        )


def generate_plot(ctx: Params, df: pd.DataFrame, bs: date, be: date) -> Figure:
    """Do the plotting work."""
    plotvar: str = ctx.var

    title = f"{ctx.sname}:: {PDICT[plotvar]} Climatology"
    subtitle = f"Simple climatology over {bs.year}-{be.year}."
    if ctx.year1 is not None:
        subtitle += f" Observed {PDICT[plotvar]} for {ctx.year1}"
        if ctx.year2 is not None:
            subtitle += f" and {ctx.year2}"
    fig = figure(title=title, subtitle=subtitle, apctx=ctx)
    ax = fig.add_axes((0.08, 0.15, 0.9, 0.75))
    # Wants to cross 1 Jan on x-axis
    crosses_jan1 = ctx.sday > ctx.eday
    if crosses_jan1:
        if ctx.eday.month == 2 and ctx.eday.day == 29:
            ctx.eday = date(ctx.eday.year, 2, 28)
        dfnew = df.loc[pd.Timestamp(ctx.sday) :].copy()
        dfnew.index = dfnew.index.map(lambda x: x.replace(year=1999))
        df = pd.concat([dfnew, df.loc[: pd.Timestamp(ctx.sday)]])
        ctx.sday = ctx.sday.replace(year=1999)

    x = df.index.date  # type: ignore
    if plotvar == "range":
        ax.fill_between(
            x,
            df["min_range"].values,
            df["max_range"].values,
            color="#b4dab3",
            step="mid",
            label="Record Range",
        )
        ax.plot(
            x,
            df["max_range"].values,
            color="#dc300b",
            lw=1,
            drawstyle="steps-mid",
        )
        ax.plot(
            x,
            df["min_range"].values,
            color="#444e9f",
            lw=1,
            drawstyle="steps-mid",
        )
    elif plotvar == "precip":
        ax.bar(
            x,
            df["max_precip"].values,
            color="tan",
            align="center",
            label="Record Precipitation",
            width=1,
            alpha=1,
        )
        ax.scatter(
            x,
            df["avg_precip"].to_numpy(),
            color="#009900",
            label="Avg Precipitation",
            s=50,
            alpha=1,
        )
    elif plotvar in ["maxmin", "means"]:  # close enough
        ax.fill_between(
            x,
            df["avg_high"].values,
            df["max_high"].values,
            color="#f2c2a7",
            step="mid",
        )
        ax.fill_between(
            x,
            df["avg_low"].values,
            df["min_low"].values,
            color="#bbbbe2",
            step="mid",
        )
        ax.fill_between(
            x,
            df["avg_low"].values,
            df["avg_high"].values,
            color="#b4dab3",
            step="mid",
            label="Range of Ave High/Low",
        )
        ax.plot(
            x,
            df["max_high"].values,
            color="#dc300b",
            label="Record High",
            lw=1,
            drawstyle="steps-mid",
        )
        ax.plot(
            x,
            df["min_low"].values,
            color="#444e9f",
            label="Record Low",
            lw=1,
            drawstyle="steps-mid",
        )

    do_year_overlay(df, ctx, ax, "year1", "#593700", crosses_jan1)
    do_year_overlay(df, ctx, ax, "year2", "#49aaf0", crosses_jan1)

    ax.grid(True)
    ax.legend(loc=(0.1, -0.1), ncol=5)
    ax.set_ylabel(
        "Precipitation [inch]" if plotvar == "precip" else "Temperature °F"
    )
    ax.set_xlim(ctx.sday - timedelta(days=1), ctx.eday + timedelta(days=1))
    days = 1
    if ctx.eday - ctx.sday < timedelta(days=71):
        days = [1, 8, 15, 22, 29]
    elif ctx.eday - ctx.sday < timedelta(days=121):
        days = [1, 15]
    ax.xaxis.set_major_locator(DayLocator(bymonthday=days))
    ax.xaxis.set_major_formatter(DateFormatter("%b %-d"))
    return fig


def plotter(ctx: Params):
    """Go"""
    station = ctx.station
    varname = ctx.var

    bs = ctx["_nt"].sts[station]["archive_begin"]
    if bs is None:
        raise NoDataFound("No Metadata found.")
    be = ctx["_nt"].sts[station]["archive_end"]
    if be is None:
        be = date.today()
    res = (
        "# IEM Climodat https://mesonet.agron.iastate.edu/climodat/\n"
        f"# Report Generated: {date.today():%d %b %Y}\n"
        f"# Climate Record: {bs} -> {be}\n"
        f"# Site Information: [{station}] {ctx['_nt'].sts[station]['name']}\n"
        "# Contact Information: "
        "Daryl Herzmann akrherz@iastate.edu 515.294.5978\n"
    )
    query = Schema(station=station, syear=bs.year, eyear=be.year + 1)
    with get_sqlalchemy_conn("coop") as conn:
        climo = climodat_stclimo_run(query, conn)
    df = pd.DataFrame(climo["climatology"])
    if df.empty:
        raise NoDataFound("Climatology was not found.")
    df["valid"] = pd.to_datetime(
        {"year": 2000, "month": df["month"], "day": df["day"]}
    )  # type: ignore
    df = df.set_index("valid")
    for col in df.columns:
        if col.find("_years") == -1:
            continue
        df[col] = df[col].apply(lambda x: " ".join([str(i) for i in x]))
    if varname == "maxmin":
        res += (
            f"# DAILY RECORD HIGHS AND LOWS OCCURRING DURING {bs.year}-"
            f"{date.today().year} FOR "
            f"STATION NUMBER  {station}\n"
            "     JAN     FEB     MAR     APR     MAY     JUN     JUL     "
            "AUG     SEP     OCT     NOV     DEC\n"
            " DY  MX  MN  MX  MN  MX  MN  MX  MN  MX  MN  MX  MN  MX  MN  MX  "
            "MN  MX  MN  MX  MN  MX  MN  MX  MN\n"
        )
    elif varname == "means":
        res += (
            f"# DAILY MEAN HIGHS AND LOWS FOR STATION NUMBER  {station}\n"
            "     JAN     FEB     MAR     APR     MAY     JUN     JUL     "
            "AUG     SEP     OCT     NOV     DEC\n"
            " DY  MX  MN  MX  MN  MX  MN  MX  MN  MX  MN  MX  MN  MX  MN  "
            "MX  MN  MX  MN  MX  MN  MX  MN  MX  MN\n"
        )
    elif varname == "range":
        res += (
            "# RECORD LARGEST AND SMALLEST DAILY RANGES (MAX-MIN) "
            f"FOR STATION NUMBER  {station}\n"
            "     JAN     FEB     MAR     APR     MAY     JUN     JUL     "
            "AUG     SEP     OCT     NOV     DEC\n"
            " DY  MX  MN  MX  MN  MX  MN  MX  MN  MX  MN  MX  MN  MX  MN  "
            "MX  MN  MX  MN  MX  MN  MX  MN  MX  MN\n"
        )
    else:
        res += (
            f"# DAILY MAXIMUM PRECIPITATION FOR STATION NUMBER {station}\n"
            "     JAN   FEB   MAR   APR   MAY   JUN   JUL   "
            "AUG   SEP   OCT   NOV   DEC\n"
        )

    bad = "  ****" if varname == "precip" else " *** ***"
    for day in range(1, 32):
        res += f"{day:3.0f}"
        for mo in range(1, 13):
            try:
                ts = datetime(2000, mo, day)
                if ts not in df.index:
                    res += bad
                    continue
            except Exception:
                res += bad
                continue
            row = df.loc[ts]
            if pd.isna(row["max_high"]) or pd.isna(row["min_low"]):
                res += bad
                continue
            if varname == "maxmin":
                res += f"{row['max_high']:4.0f}{row['min_low']:4.0f}"
            elif varname == "range":
                res += f"{row['max_range']:4.0f}{row['min_range']:4.0f}"
            elif varname == "means":
                res += f"{row['avg_high']:4.0f}{row['avg_low']:4.0f}"
            else:
                res += f"{row['max_precip']:6.2f}"
        res += "\n"

    fig = generate_plot(ctx, df, bs, be)

    return fig, df, res
