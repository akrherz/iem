"""
This application plots the number of days for a
given month or period of months that a given variable was above or below
some threshold.  If you select the winter season, the year represents the
year of the December month included in the period.
"""

from datetime import date
from typing import Annotated

import pandas as pd
from pyiem.database import get_sqlalchemy_conn, sql_helper
from pyiem.exceptions import NoDataFound
from pyiem.plot import figure_axes

from iemweb.autoplot.description import (
    FloatArg,
    PlotDescription,
    SelectArg,
    YearArg,
    ZStationArg,
)
from iemweb.autoplot.params import AutoplotParams
from iemweb.util import month2months

MDICT = {
    "all": "No Month/Time Limit",
    "spring": "Spring (MAM)",
    "fall": "Fall (SON)",
    "winter": "Winter (DJF)",
    "summer": "Summer (JJA)",
    "jan": "January",
    "feb": "February",
    "mar": "March",
    "apr": "April",
    "may": "May",
    "jun": "June",
    "jul": "July",
    "aug": "August",
    "sep": "September",
    "oct": "October",
    "nov": "November",
    "dec": "December",
}

METRICS = {
    "avg_sknt": "Avg Wind Speed (kts)",
    "max_sknt": "Max Wind Speed (kts)",
    "max_gust": "Max Wind Speed Gust (kts)",
    "max_tmpf": "Max Air Temp (°F)",
    "min_tmpf": "Min Air Temp (°F)",
    "max_dwpf": "Max Dew Point Temp (°F)",
    "min_dwpf": "Min Dew Point Temp (°F)",
    "max_feel": "Max Feels Like Temperature (°F)",
    "avg_feel": "Avg Feels Like Temperature (°F)",
    "min_feel": "Min Feels Like Temperature (°F)",
    "max_rh": "Max Relative Humidity (%)",
    "avg_rh": "Avg Relative Humidity (%)",
    "min_rh": "Min Relative Humidity (%)",
    "pday": "Precipitation (inch)",
}

DIRS = {"aoa": "At or Above", "below": "Below"}


class Params(AutoplotParams):
    """Request parameters."""

    zstation: Annotated[
        str, ZStationArg(network="IA_ASOS", label="Select Station:")
    ] = "AMW"
    var: Annotated[str, SelectArg(label="Which Variable", options=METRICS)] = (
        "max_dwpf"
    )
    dir: Annotated[
        str, SelectArg(label="Threshold Direction:", options=DIRS)
    ] = "aoa"
    thres: Annotated[float, FloatArg(label="Threshold")] = 65
    month: Annotated[str, SelectArg(label="Month Limiter", options=MDICT)] = (
        "all"
    )
    year: Annotated[
        int,
        YearArg(
            min=1900,
            label="Year to Highlight",
            default=lambda: date.today().year,
        ),
    ]


def get_description() -> PlotDescription:
    """Return a description of how to call this plotter."""
    return PlotDescription.from_model(
        Params, description=__doc__ or "", data=True, cache=86400
    )


def add_context(ctx: Params):
    """Do the processing work"""

    station = ctx.zstation
    month = ctx.month
    varname = ctx.var
    mydir = ctx.dir
    threshold = ctx.thres

    months = month2months(month)

    opp = ">=" if mydir == "aoa" else "<"
    months_to_offset = [99]
    ctx["xlabel"] = "Year"
    if month == "winter":
        ctx["xlabel"] = "Year of December in (Dec-Jan-Feb)"
        months_to_offset = [1, 2]
    with get_sqlalchemy_conn("iem") as conn:
        ctx["df"] = pd.read_sql(
            sql_helper(
                """
            SELECT case when extract(month from day) = ANY(:moff)
            then extract(year from day) - 1 else extract(year from day) end
            as year,
            sum(case when {varname} {opp} :t then 1 else 0 end) as count
            from summary s JOIN stations t on (s.iemid = t.iemid)
            WHERE t.id = :station and t.network = :network
            and extract(month from day) = ANY(:months)
            and {varname} is not null
            GROUP by year ORDER by year ASC
            """,
                varname=varname,
                opp=opp,
            ),
            conn,
            params={
                "t": threshold,
                "station": station,
                "network": ctx["network"],
                "moff": months_to_offset,
                "months": months,
            },
            index_col="year",
        )
    ctx["title"] = "(%s) %s %s %.0f" % (
        MDICT[ctx.month],
        METRICS[ctx.var],
        DIRS[ctx.dir],
        ctx.thres,
    )
    ctx["subtitle"] = ctx.sname


def get_highcharts(ctx: Params) -> str:
    """Highcharts output"""
    add_context(ctx)
    ctx["df"] = ctx["df"].reset_index()
    data = ctx["df"][["year", "count"]].to_json(orient="values")
    containername = ctx["_e"]

    return f"""
Highcharts.chart('{containername}', {{
        chart: {{
            type: 'column'
        }},
        yAxis: {{title: {{text: 'Days'}}}},
        xAxis: {{title: {{text: '{ctx["xlabel"]}'}}}},
        title: {{text: '{ctx["title"]}'}},
        subtitle: {{text: '{ctx["subtitle"]}'}},
        tooltip: {{
            shared: true
        }},
        plotOptions: {{
            column: {{
                minPointLength: 3,
                stickyTracking: true,
                findNearestPointBy: 'x'
            }}
        }},
        series: [{{
            name: 'Days',
            data: {data}
        }}]
    }});
    """


def plotter(ctx: Params):
    """Go"""
    add_context(ctx)
    df = ctx["df"]
    if df.empty:
        raise NoDataFound("Database query found no data!")

    (fig, ax) = figure_axes(
        apctx=ctx, title=ctx["title"], subtitle=ctx["subtitle"]
    )
    ax.bar(
        df.index.values, df["count"], align="center", fc="green", ec="green"
    )
    if ctx.year in df.index:
        ax.bar(
            ctx.year,
            df.at[ctx.year, "count"],
            align="center",
            fc="red",
            ec="red",
            zorder=5,
        )
    ax.grid(True)
    ax.set_ylabel("Days Per Period")
    ax.set_xlabel(ctx["xlabel"])
    ax.set_xlim(df.index.min() - 0.5, df.index.max() + 0.5)
    avgv = df["count"].mean()
    ax.axhline(avgv)
    ax.text(df.index.max() + 1, avgv, f"{avgv:.1f}")
    return fig, df
