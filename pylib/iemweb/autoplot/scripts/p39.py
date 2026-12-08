"""
This autoplot attempts to provide probabilities of some month/year besting
some previous month/year.  These probabilities are built by appending all
previous years on record onto the current month to date or year to date
value.  The theory is that the past provides an envelope of what is possible
for the future.  This autoplot is not an exact science as leap days and other
calendar quirks can make an off-by-one situation with the data comparisons.
"""

import datetime as dt
from calendar import month_name, monthrange
from datetime import date, timedelta
from typing import Annotated

import numpy as np
import pandas as pd
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import NoDataFound
from pyiem.plot import figure_axes
from sqlalchemy.engine import Connection

from iemweb.autoplot import ARG_STATION
from iemweb.autoplot.description import (
    DateArg,
    MonthArg,
    PlotDescription,
    SelectArg,
    YearArg,
)
from iemweb.autoplot.params import AutoplotParams

PDICT = {
    "manual": "Select comparison month/year manually",
    "high": "Based on effective date, find maximum record for same month/year",
    "low": "Based on effective date, find minimum record for same month/year",
}
PDICT2 = {
    "month": "Create scenarios for given month",
    "year": "Create scenarios for given year",
}
VDICT = {
    "avg_temp": "Average Temperature",
    "total_precip": "Total Precipitation",
}


class Params(AutoplotParams):
    """Request parameters."""

    station: Annotated[str, ARG_STATION] = "IATAME"
    which: Annotated[str, SelectArg(label="Scenario Type", options=PDICT2)] = (
        "month"
    )
    var: Annotated[str, SelectArg(options=VDICT, label="Variable to Plot")] = (
        "avg_temp"
    )
    compare: Annotated[
        str, SelectArg(label="How to compare?", options=PDICT)
    ] = "manual"
    year: Annotated[
        int,
        YearArg(
            min=1800,
            label="Select Year to Compare With:",
            default=lambda: (
                (date.today().replace(day=1) - timedelta(days=25)).year
            ),
        ),
    ]
    month: Annotated[
        int,
        MonthArg(
            label="Select Month to Compare With:",
            default=lambda: (
                (date.today().replace(day=1) - timedelta(days=25)).month
            ),
        ),
    ]
    date: Annotated[
        dt.date,
        DateArg(
            min="1893/01/01",
            label="Effective Date (Can not be Feb 29th, sorry).",
            default=lambda: date.today().strftime("%Y/%m/%d"),
        ),
    ]


def get_description() -> PlotDescription:
    """Return a description of how to call this plotter."""
    return PlotDescription.from_model(Params, description=__doc__ or "")


def compute_comparison(ctx: Params, cursor):
    """Figure out what the user wants."""
    year = ctx.year
    month = ctx.month
    compare = ctx.compare
    if compare == "manual":
        return year, month
    station = ctx.station
    effective_date = ctx.date
    valid_condition = (
        "high is not null and low is not null"
        if compare == "high"
        else "precip is not null"
    )
    month_limit = "" if ctx.which == "year" else "and month = :month"
    res = cursor.execute(
        sql_helper(
            """
        select year, avg((high+low)/2) as avg_temp,
        sum(precip) as total_precip from alldata
        where station = :station {month_limit} and year != :year
        and {valid_condition}
        GROUP by year
        ORDER by {varname} {mydir} LIMIT 1
        """,
            mydir="desc" if compare == "high" else "asc",
            varname=ctx.var,
            valid_condition=valid_condition,
            month_limit=month_limit,
        ),
        {
            "station": station,
            "month": effective_date.month,
            "year": effective_date.year,
        },
    )
    row = res.fetchone()
    if row is None:
        raise NoDataFound("Failed to dynamically compute comparison year")
    return row[0], 1 if ctx.which == "year" else effective_date.month


def real_plotter(ctx: Params, conn: Connection):
    """Go"""
    # This is when scenarios are used to construct the to date stats
    scenario_start_date: date = ctx.date
    if scenario_start_date.strftime("%m%d") == "0229":
        raise NoDataFound("Leap day data is not supported.")
    station = ctx.station
    # Figure out the comparison year and month based on the context
    comparison_year, comparison_month = compute_comparison(ctx, conn)

    # These are inclusive start and end dates used for data loading.
    sts = date(
        scenario_start_date.year,
        1 if ctx.which == "year" else scenario_start_date.month,
        1,
    )
    inclusive_ets = date(
        scenario_start_date.year,
        12 if ctx.which == "year" else scenario_start_date.month,
        monthrange(
            scenario_start_date.year,
            12 if ctx.which == "year" else scenario_start_date.month,
        )[1],
    )
    month_limiter = "and month = :month"
    if ctx.which == "year":
        month_limiter = ""

    col = "t" if ctx.var == "avg_temp" else "p"

    # comparison to beat
    res = conn.execute(
        sql_helper(
            """
    SELECT sday, (high+low)/2. as t, precip as p from
    alldata WHERE station = :station and year = :year {month_limiter}
    ORDER by day ASC""",
            month_limiter=month_limiter,
        ),
        {
            "station": station,
            "year": comparison_year,
            "month": comparison_month,
        },
    )
    comparison_obs = [float(row[col]) for row in res.mappings()]

    # Figure out the x-size of the storage array
    days = (inclusive_ets - sts).days + 1
    # If we have leap day involved, extend by one
    if days == 365:
        days += 1

    # observed values, which can not include the scenario start date.
    res = conn.execute(
        sql_helper(
            """
    SELECT sday, (high+low)/2. as t, precip as p from
    alldata WHERE station = :station and year = :year {month_limiter}
    and day < :dt
    ORDER by day ASC""",
            month_limiter=month_limiter,
        ),
        {
            "station": station,
            "year": scenario_start_date.year,
            "month": scenario_start_date.month,
            "dt": scenario_start_date,
        },
    )
    observed = [float(row[col]) for row in res.mappings()]

    # build history for the scenario_start_date, which can not include this yr
    res = conn.execute(
        sql_helper(
            """
    SELECT year, day, (high+low)/2. as t, precip as p from alldata
    WHERE station = :station and sday >= :sdate and sday <= :edate
    and year < :last_year
    ORDER by day ASC"""
        ),
        {
            "station": station,
            "sdate": scenario_start_date.strftime("%m%d"),
            "edate": inclusive_ets.strftime("%m%d"),
            "last_year": scenario_start_date.year,
        },
    )

    row = res.mappings().fetchone()
    if row is None:
        raise NoDataFound("Failed to find historical data for scenario")
    baseyear = row["year"]
    data = np.ma.ones((scenario_start_date.year - row["year"], days)) * -99
    offset = (row["day"] - sts.replace(year=row["year"])).days
    data[row["year"] - baseyear, offset] = row[col]
    for row in res.mappings():
        offset = (row["day"] - sts.replace(year=row["year"])).days
        data[row["year"] - baseyear, offset] = row[col]

    # Replace each year of data with the observed values
    for yr in range(data.shape[0]):
        data[yr, : len(observed)] = observed
        # Repeat the last column, meh
        if data[yr, -1] == -99:
            data[yr, -1] = data[yr, -2]

    # Set anything with -99 sentinel value as masked
    data.mask = data < -98
    cumstat = np.ma.zeros(np.shape(data))
    comparison_cumstat = []
    func = np.nanmean if ctx.var == "avg_temp" else np.nansum
    for i in range(days):
        cumstat[:, i] = func(data[:, : i + 1], 1)
        comparison_cumstat.append(func(comparison_obs[: i + 1]))
    cumstat.mask = data.mask

    years = np.shape(data)[0]
    beats = 0
    for yr in range(years):
        if cumstat[yr, -1] > comparison_cumstat[-1]:
            beats += 1
    title = f"{ctx.sname} Historical Scenarios"
    freq = beats / float(years) * 100.0
    edate = scenario_start_date - timedelta(days=1)
    labelbeats = f"{comparison_year}"
    if ctx.which == "month":
        labelbeats += f" {month_name[comparison_month]}"
    subtitle = (
        f"Obs:{sts:%b %-d}-{edate:%b %-d} {scenario_start_date:%Y} + "
        f"Scenarios: {scenario_start_date:%b %-d}-{inclusive_ets:%b %-d} "
        f"[{baseyear}-{scenario_start_date.year - 1}] "
        f"beats {labelbeats} ({beats}/{years} {freq:.1f}%)"
    )

    (fig, ax) = figure_axes(title=title, subtitle=subtitle, apctx=ctx)

    xaxis = pd.date_range(start=sts, periods=days)

    for yr in range(years):
        ax.plot(xaxis, cumstat[yr, :], zorder=1, color="tan")

    units = "°F" if ctx.var == "avg_temp" else "in"
    if observed:
        observed_cum = [func(observed[: i + 1]) for i in range(len(observed))]
        ax.plot(
            pd.date_range(start=sts, periods=len(observed_cum)),
            observed_cum,
            zorder=3,
            lw=2,
            color="blue",
            label=f"{sts:%Y}, {observed_cum[-1]:.2f}{units}",
        )
    comparison_cum = [
        func(comparison_obs[: i + 1]) for i in range(len(comparison_obs))
    ]
    complabel = (
        "" if ctx.which == "year" else f" {month_name[comparison_month]}"
    )
    if comparison_cum:
        # This ensures the plot looks OK, alas, undefined param space if these
        # do not align
        compdays = min(len(comparison_cum), days)
        ax.plot(
            pd.date_range(start=sts, periods=compdays),
            comparison_cum[:compdays],
            lw=2,
            color="brown",
            linestyle="-.",
            zorder=2,
            label=(
                f"{comparison_year}{complabel}, "
                f"{comparison_cum[-1]:.2f}{units}"
            ),
        )

    label_day_of_months = [1, 8, 15, 22, 29]
    if days > 45:
        label_day_of_months = [1]
    xlabels = []
    xticks = []
    for dt_ in pd.date_range(start=sts, periods=days):
        if dt_.day in label_day_of_months:
            xlabels.append(f"{dt_:%b %-d}")
            xticks.append(dt_)
    ax.set_xticks(xticks)  # type: ignore
    ax.set_xticklabels(xlabels)
    ax.set_ylabel(f"To Date {VDICT[ctx.var]} {units}")
    ax.set_xlabel("Date")
    ax.grid(True)
    ax.legend(loc="best", fontsize=10)

    return fig


def plotter(ctx: Params):
    """Go"""
    with get_sqlalchemy_conn("coop") as conn:
        return real_plotter(ctx, conn)
